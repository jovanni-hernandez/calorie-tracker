"""External nutrition database clients."""

import re
from dataclasses import dataclass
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
    serving_weight = _number(nutriments.get("serving_quantity"))
    return {
        "name": product.get("product_name") or f"UPC {barcode}",
        "brand": product.get("brands"),
        "source": "open_food_facts",
        "serving_size": product.get("serving_size"),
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
_GRAMS_IN_SERVING = re.compile(r"(\d+(?:\.\d+)?)\s*(?:g|grams?)\b", re.IGNORECASE)


def normalize_food_search_query(query: str) -> str:
    """Remove a leading portion phrase while preserving the food name."""
    normalized = " ".join(query.split()).strip()
    previous = ""
    while normalized and normalized != previous:
        previous = normalized
        normalized = _PORTION_PREFIX.sub("", normalized, count=1).strip()
    return normalized or " ".join(query.split()).strip()


def _usda_search_serving_details(
    food: dict[str, Any],
) -> tuple[float, float | None, str | None]:
    """Use USDA's stated serving or first listed household portion."""
    if food.get("servingSize"):
        return _usda_serving_details(food)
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
            or f"{grams:g} g"
        )
        return grams / 100.0, grams, str(description)
    return 1.0, 100.0, "100 g"


def _usda_search_candidate(food: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one USDA record to complete macros for its default portion."""
    fdc_id = food.get("fdcId")
    if fdc_id is None:
        return None
    nutrients = food.get("foodNutrients", [])
    if not isinstance(nutrients, list):
        return None
    scale, serving_weight_g, serving_size = _usda_search_serving_details(food)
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


def _open_food_facts_search_candidate(
    hit: dict[str, Any],
) -> dict[str, Any] | None:
    """Convert one Open Food Facts search hit to complete serving facts."""
    product = hit.get("_source", hit)
    if not isinstance(product, dict):
        return None
    code = str(product.get("code", "")).strip()
    nutriments = product.get("nutriments")
    if not code or not isinstance(nutriments, dict):
        return None

    serving_size = str(product.get("serving_size") or "").strip()
    serving_weight_g = _number(
        product.get("serving_quantity", nutriments.get("serving_quantity"))
    )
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
            match = _GRAMS_IN_SERVING.search(serving_size)
            serving_weight_g = float(match.group(1)) if match else None
        if serving_weight_g is None or serving_weight_g <= 0:
            serving_weight_g = 100.0
            serving_size = "100 g"
        else:
            serving_size = serving_size or f"{serving_weight_g:g} g"
        scale = serving_weight_g / 100.0
        macros = {key: value * scale for key, value in per_100g.items() if value is not None}
    else:
        return None

    brands = product.get("brands")
    brand = ", ".join(str(value) for value in brands) if isinstance(brands, list) else brands
    return {
        "source_record_id": code,
        "upc": code if re.fullmatch(r"\d{8,14}", code) else None,
        "name": product.get("product_name") or f"Open Food Facts item {code}",
        "brand": brand,
        "source": "open_food_facts",
        "serving_size": serving_size or "Database serving",
        "serving_weight_g": serving_weight_g,
        **macros,
    }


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
            candidates = [
                candidate
                for food in foods
                if isinstance(food, dict)
                if (candidate := _usda_search_candidate(food)) is not None
            ]
            providers["usda"] = "found" if candidates else "not_found"
        except (httpx.HTTPError, ValueError):
            providers["usda"] = "unavailable"
            candidates = []
        if candidates:
            return FoodSearchResult(candidates=candidates[:8], providers=providers)

    try:
        response = httpx.post(
            "https://search.openfoodfacts.org/search",
            headers={
                "Content-Type": "application/json",
                "User-Agent": "HA-Calorie-Tracker/0.2.4 (self-hosted Home Assistant app)",
            },
            json={
                "q": search_query,
                "page": 1,
                "page_size": 12,
                "langs": ["en"],
                "fields": [
                    "code",
                    "product_name",
                    "brands",
                    "serving_size",
                    "serving_quantity",
                    "nutriments",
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
        candidates = [
            candidate
            for hit in hits
            if isinstance(hit, dict)
            if (candidate := _open_food_facts_search_candidate(hit)) is not None
        ]
        providers["open_food_facts"] = "found" if candidates else "not_found"
    except (httpx.HTTPError, ValueError):
        providers["open_food_facts"] = "unavailable"
        candidates = []

    return FoodSearchResult(candidates=candidates[:8], providers=providers)
