"""External nutrition database clients."""

import re
from dataclasses import dataclass
from math import isclose
from typing import Any, Literal

import httpx

from calorie_tracker.config import get_settings

ProviderStatus = Literal[
    "found",
    "not_found",
    "unavailable",
    "not_configured",
    "not_checked",
]


@dataclass(frozen=True)
class BarcodeLookupResult:
    """Nutrition facts and the outcome from each provider."""

    facts: dict[str, Any] | None
    providers: dict[str, ProviderStatus]


@dataclass(frozen=True)
class FoodSearchResult:
    """Complete database-backed foods returned for a text search."""

    candidates: list[dict[str, Any]]
    providers: dict[str, ProviderStatus]


def _number(value: object) -> float | None:
    """Return a non-negative numeric value when parseable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 else None


_GRAMS_PER_UNIT = {
    "g": 1.0,
    "gm": 1.0,
    "grm": 1.0,
    "gram": 1.0,
    "grams": 1.0,
    "kg": 1000.0,
    "mg": 0.001,
    "oz": 28.349523125,
    "ounce": 28.349523125,
    "ounces": 28.349523125,
    "lb": 453.59237,
    "lbs": 453.59237,
    "pound": 453.59237,
    "pounds": 453.59237,
}


def _quantity_to_grams(quantity: float | None, unit: str) -> float | None:
    """Convert a database-provided mass quantity to grams."""
    if quantity is None or quantity <= 0:
        return None
    grams_per_unit = _GRAMS_PER_UNIT.get(unit.strip().lower())
    return quantity * grams_per_unit if grams_per_unit is not None else None


def _nutrient_value(nutrients: list[dict[str, Any]], *names: str) -> float | None:
    """Find the first requested nutrient, preferring kcal for energy."""
    for name in names:
        matching = [item for item in nutrients if name in str(item.get("nutrientName", "")).lower()]
        if name == "energy":
            matching.sort(key=lambda item: item.get("unitName") != "kcal")
        for nutrient in matching:
            value = _number(nutrient.get("value"))
            if value is not None:
                return value
    return None


def _has_complete_nutrition(facts: dict[str, Any]) -> bool:
    """Return whether a provider supplied all macros needed for meal logging."""
    return all(
        facts.get(key) is not None for key in ("calories", "protein_g", "carbs_g", "fat_g")
    )


def _usda_serving_details(food: dict[str, Any]) -> tuple[float, float | None, str | None]:
    """Convert USDA's per-100-g nutrients and serving quantity to a usable basis."""
    size = _number(food.get("servingSize"))
    unit = str(food.get("servingSizeUnit", "")).strip().lower()
    grams_per_unit: dict[str, float] = {
        "g": 1.0,
        "mlt": 1.0,
        "ml": 1.0,
        "kg": 1000.0,
        "mg": 0.001,
        "oz": 28.349523125,
        "l": 1000.0,
    }
    if size is None or size <= 0 or unit not in grams_per_unit:
        return 1.0, 100.0, "100 g"
    quantity_in_grams = size * grams_per_unit[unit]
    is_volume = unit in {"mlt", "ml", "l"}
    serving_size = food.get("householdServingFullText") or f"{size:g} {unit}"
    return quantity_in_grams / 100.0, None if is_volume else quantity_in_grams, serving_size


def _from_usda(barcode: str) -> dict[str, Any] | None:
    key = get_settings().usda_api_key.get_secret_value()
    if not key:
        return None
    response = httpx.post(
        "https://api.nal.usda.gov/fdc/v1/foods/search",
        params={"api_key": key},
        json={"query": barcode, "dataType": ["Branded"], "pageSize": 25},
        timeout=12,
    )
    response.raise_for_status()
    foods = response.json().get("foods", [])
    for food in foods:
        if str(food.get("gtinUpc", "")).lstrip("0") != barcode.lstrip("0"):
            continue
        nutrients = food.get("foodNutrients", [])
        scale, serving_weight_g, serving_size = _usda_serving_details(food)

        return {
            "name": food.get("description") or f"UPC {barcode}",
            "brand": food.get("brandOwner"),
            "source": "usda",
            "serving_size": serving_size,
            "serving_weight_g": serving_weight_g,
            "calories": _scaled_nutrient_value(nutrients, scale, "energy"),
            "protein_g": _scaled_nutrient_value(nutrients, scale, "protein"),
            "carbs_g": _scaled_nutrient_value(nutrients, scale, "carbohydrate"),
            "fat_g": _scaled_nutrient_value(nutrients, scale, "total lipid"),
        }
    return None


def _scaled_nutrient_value(
    nutrients: list[dict[str, Any]], scale: float, *names: str
) -> float | None:
    """Scale one USDA per-100-g nutrient to the product's serving."""
    value = _nutrient_value(nutrients, *names)
    return value * scale if value is not None else None


def _from_open_food_facts(barcode: str) -> dict[str, Any] | None:
    response = httpx.get(
        f"https://world.openfoodfacts.org/api/v3/product/{barcode}.json",
        headers={"User-Agent": "HA-Calorie-Tracker/0.1 (self-hosted Home Assistant app)"},
        timeout=12,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") not in (1, "success", "success_with_warnings"):
        if payload.get("status") in (0, "failure"):
            return None
        raise ValueError("Open Food Facts returned an unrecognized status")
    product = payload.get("product", {})
    if str(product.get("code", "")).lstrip("0") != barcode.lstrip("0"):
        return None
    nutriments = product.get("nutriments", {})
    serving_size = str(product.get("serving_size") or "")
    serving_quantity = _number(product.get("serving_quantity"))
    serving_unit = str(product.get("serving_quantity_unit") or "").strip().lower()
    serving_weight = _quantity_to_grams(serving_quantity, serving_unit)
    if serving_weight is None:
        serving_weight = _serving_weight_in_grams(serving_size)
    if serving_weight is None and serving_quantity is None:
        # Preserve compatibility with older OFF payloads that expose only this field.
        serving_weight = _number(nutriments.get("serving_quantity"))
    return {
        "name": product.get("product_name") or f"UPC {barcode}",
        "brand": product.get("brands"),
        "source": "open_food_facts",
        "serving_size": serving_size or None,
        "serving_weight_g": serving_weight,
        "calories": _number(nutriments.get("energy-kcal_serving")),
        "protein_g": _number(nutriments.get("proteins_serving")),
        "carbs_g": _number(nutriments.get("carbohydrates_serving")),
        "fat_g": _number(nutriments.get("fat_serving")),
    }


def lookup_barcode(barcode: str) -> BarcodeLookupResult:
    """Try both providers, preferring explicit per-serving Open Food Facts data."""
    settings = get_settings()
    has_usda_key = bool(settings.usda_api_key.get_secret_value())
    providers: dict[str, ProviderStatus] = {
        "usda": "not_checked" if has_usda_key else "not_configured",
        "open_food_facts": "not_checked",
    }
    candidates: list[dict[str, Any]] = []

    if has_usda_key:
        try:
            result = _from_usda(barcode)
        except (httpx.HTTPError, ValueError):
            providers["usda"] = "unavailable"
        else:
            providers["usda"] = "found" if result else "not_found"
            if result:
                candidates.append(result)

    try:
        result = _from_open_food_facts(barcode)
    except httpx.HTTPStatusError as error:
        providers["open_food_facts"] = (
            "not_found" if error.response.status_code == 404 else "unavailable"
        )
    except (httpx.HTTPError, ValueError):
        providers["open_food_facts"] = "unavailable"
    else:
        providers["open_food_facts"] = "found" if result else "not_found"
        if result:
            candidates.append(result)
            if _has_complete_nutrition(result):
                return BarcodeLookupResult(facts=result, providers=providers)

    if not candidates:
        return BarcodeLookupResult(facts=None, providers=providers)
    usda_result = next((item for item in candidates if item.get("source") == "usda"), None)
    if usda_result:
        return BarcodeLookupResult(facts=usda_result, providers=providers)
    return BarcodeLookupResult(
        facts=max(
            candidates,
            key=lambda item: sum(
                item.get(key) is not None
                for key in ("calories", "protein_g", "carbs_g", "fat_g")
            ),
        ),
        providers=providers,
    )


_PORTION_PREFIX = re.compile(
    r"^(?:(?:a|an|one|two|three|\d+(?:\.\d+)?|\d+/\d+)\s+)?"
    r"(?:(?:small|medium|large|extra[- ]large)\s+)?"
    r"(?:glass(?:es)?|cups?|bowls?|servings?|portions?|pieces?|slices?|scoops?|handfuls?)"
    r"\s+(?:of\s+)?",
    re.IGNORECASE,
)
_SERVING_WEIGHT = re.compile(
    r"(?P<quantity>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>grams?|g|kg|mg|ounces?|oz|pounds?|lbs?|gm|grm)\b",
    re.IGNORECASE,
)
_MASS_ONLY_SERVING = re.compile(
    r"\s*(?P<quantity>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>grams?|g|kg|mg|ounces?|oz|pounds?|lbs?|gm|grm|mlt|ml|liters?|l)\s*",
    re.IGNORECASE,
)
_MC_PRODUCT_PREFIX = re.compile(
    r"\bMc(?!(?:Donald(?:'s|s)?)\b)(?=[A-Z])",
    re.IGNORECASE,
)
_WORD_APOSTROPHE = re.compile(r"(?<=\w)['’](?=\w)")


def _serving_weight_in_grams(serving_size: str) -> float | None:
    """Extract a database-stated mass from a serving label."""
    match = _SERVING_WEIGHT.search(serving_size)
    if match is None:
        return None
    return _quantity_to_grams(float(match.group("quantity")), match.group("unit"))


def normalize_food_search_query(query: str) -> str:
    """Remove a leading portion phrase while preserving the food name."""
    normalized = " ".join(query.split()).strip()
    previous = ""
    while normalized and normalized != previous:
        previous = normalized
        normalized = _PORTION_PREFIX.sub("", normalized, count=1).strip()
    return normalized or " ".join(query.split()).strip()


def _has_named_serving(serving_size: str | None) -> bool:
    """Require a household/item serving, not a bare mass or volume basis."""
    return bool(serving_size and not _MASS_ONLY_SERVING.fullmatch(serving_size))


def _open_food_facts_queries(query: str) -> list[str]:
    """Try spelling variants for common Mc-prefixed product names."""
    variants = [query]
    without_apostrophes = _WORD_APOSTROPHE.sub("", query)
    if without_apostrophes != query:
        variants.append(without_apostrophes)
    spaced_mc_names = _MC_PRODUCT_PREFIX.sub("Mc ", without_apostrophes)
    if spaced_mc_names != without_apostrophes:
        variants.append(spaced_mc_names)
    return list(dict.fromkeys(variants))


def _usda_search_serving_details(
    food: dict[str, Any],
) -> tuple[float, float, str] | None:
    """Use a named USDA serving whose mass is explicitly supplied in the record."""
    size = _number(food.get("servingSize"))
    unit = str(food.get("servingSizeUnit", "")).strip().lower()
    serving_weight_g = _quantity_to_grams(size, unit)
    if serving_weight_g is not None:
        serving_size = str(
            food.get("householdServingFullText") or f"{size:g} {unit}"
        ).strip()
        if _has_named_serving(serving_size):
            return serving_weight_g / 100.0, serving_weight_g, serving_size

    portions = food.get("foodPortions", [])
    if not isinstance(portions, list):
        portions = []
    for portion in portions:
        if not isinstance(portion, dict):
            continue
        grams = _number(portion.get("gramWeight"))
        if grams is None or grams <= 0:
            continue
        description = (
            portion.get("portionDescription")
            or portion.get("modifier")
            or portion.get("measureUnitName")
        )
        if description is None or not _has_named_serving(str(description).strip()):
            continue
        return grams / 100.0, grams, str(description).strip()
    return None


def _usda_search_candidate(food: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one USDA record to complete macros for its default portion."""
    fdc_id = food.get("fdcId")
    if fdc_id is None:
        return None
    nutrients = food.get("foodNutrients", [])
    if not isinstance(nutrients, list):
        return None
    serving_details = _usda_search_serving_details(food)
    if serving_details is None:
        return None
    scale, serving_weight_g, serving_size = serving_details
    upc = str(food.get("gtinUpc", "")).strip()
    candidate = {
        "source_record_id": str(fdc_id),
        "upc": upc if re.fullmatch(r"\d{8,14}", upc) else None,
        "name": food.get("description") or "USDA food",
        "brand": food.get("brandOwner") or food.get("brandName"),
        "source": "usda",
        "serving_size": serving_size,
        "serving_weight_g": serving_weight_g,
        "calories": _scaled_nutrient_value(nutrients, scale, "energy"),
        "protein_g": _scaled_nutrient_value(nutrients, scale, "protein"),
        "carbs_g": _scaled_nutrient_value(nutrients, scale, "carbohydrate"),
        "fat_g": _scaled_nutrient_value(nutrients, scale, "total lipid"),
    }
    return candidate if _has_complete_nutrition(candidate) else None


def _usda_has_complete_search_nutrition(food: dict[str, Any]) -> bool:
    """Check whether a USDA search result has the four macros before detail lookup."""
    nutrients = food.get("foodNutrients")
    if not isinstance(nutrients, list):
        return False
    return all(
        _nutrient_value(nutrients, name) is not None
        for name in ("energy", "protein", "carbohydrate", "total lipid")
    )


def _mc_product_tokens(value: str) -> set[str]:
    """Find Mc-prefixed product names, joining split forms such as “Mc Chicken”."""
    normalized = _WORD_APOSTROPHE.sub("", value.casefold())
    words = re.findall(r"[a-z0-9]+", normalized)
    tokens = {
        word
        for word in words
        if word.startswith("mc") and word != "mcdonalds"
    }
    tokens.update(
        f"{first}{second}"
        for first, second in zip(words, words[1:], strict=False)
        if first == "mc"
    )
    return tokens


def _usda_candidate_matches_query(candidate: dict[str, Any], query: str) -> bool:
    """Avoid returning a different McDonald's item for a Mc-prefixed product query."""
    query_products = _mc_product_tokens(query)
    if not query_products:
        return True
    candidate_text = f"{candidate.get('name', '')} {candidate.get('brand', '')}"
    return query_products.issubset(_mc_product_tokens(candidate_text))


def _usda_search_candidates(
    foods: list[dict[str, Any]], api_key: str, query: str
) -> tuple[list[dict[str, Any]], bool]:
    """Normalize search hits, enriching portionless records with full USDA details."""
    candidates_by_id: dict[str, dict[str, Any]] = {}
    needs_details: dict[str, dict[str, Any]] = {}
    for food in foods:
        fdc_id = food.get("fdcId")
        if fdc_id is None:
            continue
        if not _usda_candidate_matches_query(
            {
                "name": food.get("description"),
                "brand": food.get("brandOwner") or food.get("brandName"),
            },
            query,
        ):
            continue
        record_id = str(fdc_id)
        candidate = _usda_search_candidate(food)
        if candidate is not None:
            candidates_by_id[record_id] = candidate
        elif (
            _usda_has_complete_search_nutrition(food)
            and _usda_search_serving_details(food) is None
        ):
            needs_details[record_id] = food

    details_unavailable = False
    if needs_details:
        try:
            response = httpx.get(
                "https://api.nal.usda.gov/fdc/v1/foods",
                params={
                    "api_key": api_key,
                    "fdcIds": ",".join(needs_details),
                },
                timeout=12,
            )
            response.raise_for_status()
            details = response.json()
            if not isinstance(details, list):
                raise ValueError("USDA food details response was not a list")
        except (httpx.HTTPError, ValueError):
            details_unavailable = True
        else:
            for detail in details:
                if not isinstance(detail, dict) or detail.get("fdcId") is None:
                    continue
                record_id = str(detail["fdcId"])
                search_food = needs_details.get(record_id)
                if search_food is None:
                    continue
                enriched_food = dict(search_food)
                for field in (
                    "servingSize",
                    "servingSizeUnit",
                    "householdServingFullText",
                    "foodPortions",
                ):
                    if detail.get(field) is not None:
                        enriched_food[field] = detail[field]
                candidate = _usda_search_candidate(enriched_food)
                if candidate is not None:
                    candidates_by_id[record_id] = candidate

    ordered_candidates = [
        candidates_by_id[str(food["fdcId"])]
        for food in foods
        if food.get("fdcId") is not None
        and str(food["fdcId"]) in candidates_by_id
        and _usda_candidate_matches_query(
            candidates_by_id[str(food["fdcId"])], query
        )
    ]
    return ordered_candidates, details_unavailable


def _open_food_facts_serving_is_usable(
    serving_size: str, serving_weight_g: float | None
) -> bool:
    """Accept recorded servings, but not bare 100-g/100-ml nutrition bases."""
    if _has_named_serving(serving_size):
        return True
    match = _MASS_ONLY_SERVING.fullmatch(serving_size)
    if match is None:
        return False
    quantity = float(match.group("quantity"))
    unit = match.group("unit").lower()
    weight_g = _quantity_to_grams(quantity, unit)
    if weight_g is not None:
        if serving_weight_g is not None and not isclose(
            serving_weight_g, weight_g, rel_tol=0.01
        ):
            return False
        return weight_g > 0 and not isclose(weight_g, 100.0, abs_tol=0.01)
    return quantity > 0 and not isclose(quantity, 100.0, abs_tol=0.01)


def has_usable_database_serving(
    serving_size: str | None, serving_weight_g: float | None
) -> bool:
    """Check that a database serving is more useful than a bare 100-g basis."""
    return bool(
        serving_size
        and _open_food_facts_serving_is_usable(serving_size, serving_weight_g)
    )


def _open_food_facts_country(product: dict[str, Any]) -> str | None:
    """Return a human-readable market label when OFF has recorded one."""
    countries = product.get("countries")
    if isinstance(countries, str) and countries.strip():
        return countries.strip()
    if isinstance(countries, list):
        names = [str(country).strip() for country in countries if str(country).strip()]
        if names:
            return ", ".join(names)

    tags = product.get("countries_tags")
    if not isinstance(tags, list):
        return None
    names = []
    for value in tags:
        tag = str(value).strip()
        if tag.lower().startswith("en:"):
            names.append(tag[3:].replace("-", " ").title())
        elif ":" not in tag and tag:
            names.append(tag)
    return ", ".join(dict.fromkeys(names)) or None


def _open_food_facts_product_details(code: str) -> dict[str, Any] | None:
    """Fetch the full OFF record when its search index omits nutrition facts."""
    response = httpx.get(
        f"https://world.openfoodfacts.org/api/v3/product/{code}.json",
        params={
            "fields": (
                "code,product_name,brands,countries,countries_tags,serving_size,"
                "serving_quantity,serving_quantity_unit,nutriments"
            )
        },
        headers={"User-Agent": "HA-Calorie-Tracker (self-hosted Home Assistant app)"},
        timeout=12,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Open Food Facts product response was not an object")
    if payload.get("status") not in {"success", "success_with_warnings"}:
        return None
    product = payload.get("product")
    return product if isinstance(product, dict) else None


def _open_food_facts_search_candidate(
    hit: dict[str, Any],
    details_cache: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any] | None:
    """Convert one Open Food Facts search hit to complete serving facts."""
    product = hit.get("_source", hit)
    if not isinstance(product, dict):
        return None
    code = str(product.get("code", "")).strip()
    nutriments = product.get("nutriments")
    if not code:
        return None
    if not isinstance(nutriments, dict) or not nutriments:
        if details_cache is not None and code in details_cache:
            details = details_cache[code]
        else:
            details = _open_food_facts_product_details(code)
            if details_cache is not None:
                details_cache[code] = details
        if details is None:
            return None
        product = {
            **product,
            **{key: value for key, value in details.items() if value is not None},
        }
        nutriments = product.get("nutriments")
    if not isinstance(nutriments, dict):
        return None

    serving_size = str(product.get("serving_size") or "").strip()
    serving_quantity = _number(
        product.get("serving_quantity", nutriments.get("serving_quantity"))
    )
    serving_quantity_unit = str(product.get("serving_quantity_unit") or "").strip().lower()
    serving_weight_g = _quantity_to_grams(serving_quantity, serving_quantity_unit)
    if serving_weight_g is None:
        serving_weight_g = _serving_weight_in_grams(serving_size)
    if not _open_food_facts_serving_is_usable(serving_size, serving_weight_g):
        return None
    serving_values = {
        "calories": _number(nutriments.get("energy-kcal_serving")),
        "protein_g": _number(nutriments.get("proteins_serving")),
        "carbs_g": _number(nutriments.get("carbohydrates_serving")),
        "fat_g": _number(nutriments.get("fat_serving")),
    }
    per_100g = {
        "calories": _number(nutriments.get("energy-kcal_100g")),
        "protein_g": _number(nutriments.get("proteins_100g")),
        "carbs_g": _number(nutriments.get("carbohydrates_100g")),
        "fat_g": _number(nutriments.get("fat_100g")),
    }

    if all(value is not None for value in serving_values.values()):
        macros = serving_values
    elif all(value is not None for value in per_100g.values()):
        if serving_weight_g is None:
            serving_weight_g = _serving_weight_in_grams(serving_size)
        if serving_weight_g is None or serving_weight_g <= 0:
            return None
        scale = serving_weight_g / 100.0
        macros = {key: value * scale for key, value in per_100g.items() if value is not None}
    else:
        return None

    brands = product.get("brands")
    brand = ", ".join(str(value) for value in brands) if isinstance(brands, list) else brands
    candidate = {
        "source_record_id": code,
        "upc": code if re.fullmatch(r"\d{8,14}", code) else None,
        "name": product.get("product_name") or f"Open Food Facts item {code}",
        "brand": brand,
        "source": "open_food_facts",
        "serving_size": serving_size,
        "serving_weight_g": serving_weight_g,
        **macros,
    }
    country = _open_food_facts_country(product)
    if country:
        candidate["country"] = country
    return candidate


def search_food_databases(query: str) -> FoodSearchResult:
    """Search USDA first and use Open Food Facts only when USDA has no complete hit."""
    search_query = normalize_food_search_query(query)
    settings = get_settings()
    usda_key = settings.usda_api_key.get_secret_value()
    providers: dict[str, ProviderStatus] = {
        "usda": "not_checked" if usda_key else "not_configured",
        "open_food_facts": "not_checked",
    }

    if usda_key:
        try:
            response = httpx.post(
                "https://api.nal.usda.gov/fdc/v1/foods/search",
                params={"api_key": usda_key},
                json={
                    "query": search_query,
                    "dataType": ["Branded", "Foundation", "Survey (FNDDS)"],
                    "pageSize": 12,
                },
                timeout=12,
            )
            response.raise_for_status()
            payload = response.json()
            foods = payload.get("foods", []) if isinstance(payload, dict) else []
            if not isinstance(foods, list):
                foods = []
            search_foods = [food for food in foods if isinstance(food, dict)]
            candidates, details_unavailable = _usda_search_candidates(
                search_foods, usda_key, search_query
            )
            providers["usda"] = (
                "found"
                if candidates
                else "unavailable"
                if details_unavailable
                else "not_found"
            )
        except (httpx.HTTPError, ValueError):
            providers["usda"] = "unavailable"
            candidates = []
        if candidates:
            return FoodSearchResult(candidates=candidates[:8], providers=providers)

    try:
        candidates = []
        details_unavailable = False
        details_cache: dict[str, dict[str, Any] | None] = {}
        for query_variant in _open_food_facts_queries(search_query):
            response = httpx.post(
                "https://search.openfoodfacts.org/search",
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "HA-Calorie-Tracker/0.2.4 (self-hosted Home Assistant app)",
                },
                json={
                    "q": query_variant,
                    "page": 1,
                    "page_size": 12,
                    "langs": ["en"],
                    "fields": [
                        "code",
                        "product_name",
                        "brands",
                        "serving_size",
                        "serving_quantity",
                        "serving_quantity_unit",
                        "nutriments",
                        "countries",
                        "countries_tags",
                    ],
                },
                timeout=12,
            )
            response.raise_for_status()
            payload = response.json()
            hits = payload.get("hits", []) if isinstance(payload, dict) else []
            if not isinstance(hits, list):
                hits = []
            if isinstance(payload, dict) and payload.get("errors"):
                raise ValueError("Open Food Facts search returned an error")
            candidates = []
            for hit in hits:
                if not isinstance(hit, dict):
                    continue
                try:
                    candidate = _open_food_facts_search_candidate(hit, details_cache)
                except (httpx.HTTPError, ValueError):
                    details_unavailable = True
                    continue
                if candidate is not None:
                    candidates.append(candidate)
            if candidates:
                break
        providers["open_food_facts"] = (
            "found"
            if candidates
            else "unavailable"
            if details_unavailable
            else "not_found"
        )
    except (httpx.HTTPError, ValueError):
        providers["open_food_facts"] = "unavailable"
        candidates = []

    return FoodSearchResult(candidates=candidates[:8], providers=providers)
