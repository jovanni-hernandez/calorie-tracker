"""Nutrition-provider response compatibility and diagnostics."""

from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from calorie_tracker import nutrition


def test_open_food_facts_accepts_current_success_with_warnings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The current v3 API status and zero-prefixed GTIN resolve a UPC."""
    request = httpx.Request(
        "GET", "https://world.openfoodfacts.org/api/v3/product/051000281081.json"
    )
    response = httpx.Response(
        200,
        request=request,
        json={
            "status": "success_with_warnings",
            "product": {
                "code": "0051000281081",
                "product_name": "Condensed Soup, Chicken Noodle",
                "brands": "Campbell's",
                "serving_size": "1/2 cup condensed",
                "nutriments": {
                    "serving_quantity": 120,
                    "energy-kcal_serving": 60,
                    "proteins_serving": 3,
                    "carbohydrates_serving": 8,
                    "fat_serving": 2,
                },
            },
        },
    )
    monkeypatch.setattr(nutrition.httpx, "get", lambda *args, **kwargs: response)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.lookup_barcode("051000281081")

    assert result.facts is not None
    assert result.facts["name"] == "Condensed Soup, Chicken Noodle"
    assert result.facts["brand"] == "Campbell's"
    assert result.facts["serving_weight_g"] == 120
    assert result.facts["calories"] == 60
    assert result.facts["protein_g"] == 3
    assert result.facts["carbs_g"] == 8
    assert result.facts["fat_g"] == 2
    assert result.providers == {
        "usda": "not_configured",
        "open_food_facts": "found",
    }


def test_open_food_facts_barcode_uses_database_serving_weight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The barcode path reads OFF's top-level whole-serving size and facts."""
    barcode = "1758049804446"
    request = httpx.Request(
        "GET", f"https://world.openfoodfacts.org/api/v3/product/{barcode}.json"
    )
    response = httpx.Response(
        200,
        request=request,
        json={
            "status": "success",
            "product": {
                "code": barcode,
                "product_name": "Mc Chicken - Mcdonalds",
                "brands": "Mcdonalds",
                "serving_size": "250.0g",
                "serving_quantity": 250,
                "serving_quantity_unit": "g",
                "nutriments": {
                    "energy-kcal_serving": 343,
                    "proteins_serving": 11,
                    "carbohydrates_serving": 38,
                    "fat_serving": 16,
                },
            },
        },
    )
    monkeypatch.setattr(nutrition.httpx, "get", lambda *_args, **_kwargs: response)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.lookup_barcode(barcode)

    assert result.facts == {
        "name": "Mc Chicken - Mcdonalds",
        "brand": "Mcdonalds",
        "source": "open_food_facts",
        "serving_size": "250.0g",
        "serving_weight_g": 250,
        "calories": 343,
        "protein_g": 11,
        "carbs_g": 38,
        "fat_g": 16,
    }


def test_usda_nutrients_are_scaled_to_manufacturer_serving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A USDA per-100-g record becomes facts for its 296 mL bottle serving."""
    request = httpx.Request(
        "POST", "https://api.nal.usda.gov/fdc/v1/foods/search"
    )
    response = httpx.Response(
        200,
        request=request,
        json={
            "foods": [
                {
                    "gtinUpc": "818290017710",
                    "description": "Strawberry yogurt drink",
                    "brandOwner": "Chobani",
                    "servingSize": 296,
                    "servingSizeUnit": "MLT",
                    "householdServingFullText": "1 Bottle",
                    "foodNutrients": [
                        {
                            "nutrientName": "Energy",
                            "unitName": "kcal",
                            "value": 57.4324324324324,
                        },
                        {
                            "nutrientName": "Protein",
                            "unitName": "G",
                            "value": 6.75675675675676,
                        },
                        {
                            "nutrientName": "Carbohydrate, by difference",
                            "unitName": "G",
                            "value": 4.72972972972973,
                        },
                        {
                            "nutrientName": "Total lipid (fat)",
                            "unitName": "G",
                            "value": 1.01351351351351,
                        },
                    ],
                }
            ]
        },
    )
    monkeypatch.setattr(nutrition.httpx, "post", lambda *args, **kwargs: response)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("test-key")),
    )

    result = nutrition._from_usda("818290017710")

    assert result is not None
    assert result["serving_size"] == "1 Bottle"
    assert result["serving_weight_g"] is None
    assert result["calories"] == pytest.approx(170)
    assert result["protein_g"] == pytest.approx(20)
    assert result["carbs_g"] == pytest.approx(14)
    assert result["fat_g"] == pytest.approx(3)


def test_lookup_prefers_complete_open_food_facts_serving_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit manufacturer-serving facts take priority over normalized USDA data."""
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("test-key")),
    )
    monkeypatch.setattr(
        nutrition,
        "_from_usda",
        lambda _barcode: {
            "name": "USDA product",
            "brand": "Example",
            "source": "usda",
            "serving_size": "1 Bottle",
            "serving_weight_g": None,
            "calories": 168,
            "protein_g": 19,
            "carbs_g": 14,
            "fat_g": 3,
        },
    )
    monkeypatch.setattr(
        nutrition,
        "_from_open_food_facts",
        lambda _barcode: {
            "name": "OFF product",
            "brand": "Example",
            "source": "open_food_facts",
            "serving_size": "1 bottle (296 mL)",
            "serving_weight_g": 296,
            "calories": 170,
            "protein_g": 20,
            "carbs_g": 14,
            "fat_g": 3,
        },
    )

    result = nutrition.lookup_barcode("818290017710")

    assert result.facts is not None
    assert result.facts["source"] == "open_food_facts"
    assert result.facts["calories"] == 170
    assert result.providers == {"usda": "found", "open_food_facts": "found"}


def test_provider_statuses_distinguish_no_key_from_open_food_facts_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing USDA key and a genuine OFF miss are reported separately."""
    request = httpx.Request(
        "GET", "https://world.openfoodfacts.org/api/v3/product/000000000000.json"
    )
    response = httpx.Response(404, request=request)
    monkeypatch.setattr(nutrition.httpx, "get", lambda *args, **kwargs: response)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.lookup_barcode("000000000000")

    assert result.facts is None
    assert result.providers == {
        "usda": "not_configured",
        "open_food_facts": "not_found",
    }


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("McDonald's McChicken", "McDonald's McChicken"),
        ("small glass of wine", "wine"),
        ("a small glass of wine", "wine"),
        ("two slices of pizza", "pizza"),
        ("1/2 cup of oatmeal", "oatmeal"),
    ],
)
def test_food_search_removes_portion_hint_only(query: str, expected: str) -> None:
    """Portion words help the search but do not replace the database serving."""
    assert nutrition.normalize_food_search_query(query) == expected


def test_food_search_prefers_complete_usda_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A complete USDA hit is returned without requesting the fallback."""
    calls: list[str] = []
    request = httpx.Request(
        "POST", "https://api.nal.usda.gov/fdc/v1/foods/search"
    )
    usda_response = httpx.Response(
        200,
        request=request,
        json={
            "foods": [
                {
                    "fdcId": 12345,
                    "description": "McDonald's, McChicken",
                    "brandOwner": "McDonald's",
                    "servingSize": 150,
                    "servingSizeUnit": "G",
                    "householdServingFullText": "1 sandwich",
                    "foodNutrients": [
                        {"nutrientName": "Energy", "unitName": "kcal", "value": 230},
                        {"nutrientName": "Protein", "unitName": "G", "value": 15},
                        {
                            "nutrientName": "Carbohydrate, by difference",
                            "unitName": "G",
                            "value": 40,
                        },
                        {
                            "nutrientName": "Total lipid (fat)",
                            "unitName": "G",
                            "value": 15,
                        },
                    ],
                }
            ]
        },
    )

    def fake_post(url: str, **_kwargs: object) -> httpx.Response:
        calls.append(url)
        return usda_response

    monkeypatch.setattr(nutrition.httpx, "post", fake_post)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("test-key")),
    )

    result = nutrition.search_food_databases("McDonald's McChicken")

    assert calls == ["https://api.nal.usda.gov/fdc/v1/foods/search"]
    assert result.providers == {"usda": "found", "open_food_facts": "not_checked"}
    assert result.candidates == [
        {
            "source_record_id": "12345",
            "upc": None,
            "name": "McDonald's, McChicken",
            "brand": "McDonald's",
            "source": "usda",
            "serving_size": "1 sandwich",
            "serving_weight_g": 150,
            "calories": pytest.approx(345),
            "protein_g": pytest.approx(22.5),
            "carbs_g": pytest.approx(60),
            "fat_g": pytest.approx(22.5),
        }
    ]


def test_food_search_skips_usda_mass_only_servings() -> None:
    """USDA per-100-g facts need a named, weighted serving for food search."""
    candidate = nutrition._usda_search_candidate(
        {
            "fdcId": 12345,
            "description": "McDonald's, McChicken",
            "servingSize": 100,
            "servingSizeUnit": "G",
            "foodNutrients": [
                {"nutrientName": "Energy", "unitName": "kcal", "value": 355},
                {"nutrientName": "Protein", "unitName": "G", "value": 15},
                {
                    "nutrientName": "Carbohydrate, by difference",
                    "unitName": "G",
                    "value": 40,
                },
                {"nutrientName": "Total lipid (fat)", "unitName": "G", "value": 15},
            ],
        }
    )

    assert candidate is None


def test_food_search_uses_usda_fndds_recorded_portion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """USDA full details provide the McDouble's household portion and weight."""
    search_url = "https://api.nal.usda.gov/fdc/v1/foods/search"
    details_url = "https://api.nal.usda.gov/fdc/v1/foods"
    search_response = httpx.Response(
        200,
        request=httpx.Request("POST", search_url),
        json={
            "foods": [
                {
                    "fdcId": 2706915,
                    "dataType": "Survey (FNDDS)",
                    "description": "McDouble (McDonalds)",
                    "foodNutrients": [
                        {"nutrientName": "Energy", "unitName": "kcal", "value": 282},
                        {"nutrientName": "Protein", "unitName": "G", "value": 16.24},
                        {
                            "nutrientName": "Carbohydrate, by difference",
                            "unitName": "G",
                            "value": 17.97,
                        },
                        {
                            "nutrientName": "Total lipid (fat)",
                            "unitName": "G",
                            "value": 16.18,
                        },
                    ],
                }
            ]
        },
    )
    details_response = httpx.Response(
        200,
        request=httpx.Request("GET", details_url),
        json=[
            {
                "fdcId": 2706915,
                "foodPortions": [
                    {
                        "gramWeight": 140,
                        "portionDescription": "1 double cheeseburger",
                    }
                ],
            }
        ],
    )
    details_calls: list[dict[str, object]] = []

    monkeypatch.setattr(nutrition.httpx, "post", lambda *_args, **_kwargs: search_response)

    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        assert url == details_url
        details_calls.append(kwargs)
        return details_response

    monkeypatch.setattr(nutrition.httpx, "get", fake_get)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("test-key")),
    )

    result = nutrition.search_food_databases("McDouble")

    assert result.providers == {"usda": "found", "open_food_facts": "not_checked"}
    assert details_calls == [
        {"params": {"api_key": "test-key", "fdcIds": "2706915"}, "timeout": 12}
    ]
    assert result.candidates == [
        {
            "source_record_id": "2706915",
            "upc": None,
            "name": "McDouble (McDonalds)",
            "brand": None,
            "source": "usda",
            "serving_size": "1 double cheeseburger",
            "serving_weight_g": 140,
            "calories": pytest.approx(394.8),
            "protein_g": pytest.approx(22.736),
            "carbs_g": pytest.approx(25.158),
            "fat_g": pytest.approx(22.652),
        }
    ]


def test_usda_mc_product_matching_distinguishes_mcdouble_from_mcchicken() -> None:
    """Mc-branded search terms cannot resolve to a different menu item."""
    mcdouble = {"name": "McDouble (McDonalds)", "brand": None}
    mcchicken = {"name": "Mc Chicken - Mcdonalds", "brand": "McDonald's"}

    assert not nutrition._usda_candidate_matches_query(
        mcdouble, "McDonald's McChicken"
    )
    assert nutrition._usda_candidate_matches_query(mcchicken, "McDonald's McChicken")
    assert nutrition._usda_candidate_matches_query(mcdouble, "McDouble")


def test_food_search_uses_open_food_facts_as_database_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OFF per-100-g facts scale to a named sandwich when its weight is recorded."""
    request = httpx.Request("POST", "https://search.openfoodfacts.org/search")
    calls: list[str] = []

    def fake_post(url: str, **kwargs: object) -> httpx.Response:
        calls.append(url)
        if "nal.usda.gov" in url:
            raise AssertionError("USDA must not be called without an API key")
        assert kwargs["json"]["q"] == "McDonald's McChicken"  # type: ignore[index]
        return httpx.Response(
            200,
            request=request,
            json={
                "hits": [
                    {
                        "code": "5012345678900",
                        "product_name": "McDonald's McChicken",
                        "brands": ["McDonald's"],
                        "serving_size": "1 sandwich (150 g)",
                        "serving_quantity": 150,
                        "serving_quantity_unit": "g",
                        "nutriments": {
                            "energy-kcal_100g": 355,
                            "proteins_100g": 15,
                            "carbohydrates_100g": 40,
                            "fat_100g": 15,
                        },
                    }
                ]
            },
        )

    monkeypatch.setattr(nutrition.httpx, "post", fake_post)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.search_food_databases("McDonald's McChicken")

    assert calls == ["https://search.openfoodfacts.org/search"]
    assert result.providers == {"usda": "not_configured", "open_food_facts": "found"}
    assert result.candidates[0] == {
        "source_record_id": "5012345678900",
        "upc": "5012345678900",
        "name": "McDonald's McChicken",
        "brand": "McDonald's",
        "source": "open_food_facts",
        "serving_size": "1 sandwich (150 g)",
        "serving_weight_g": 150,
        "calories": pytest.approx(532.5),
        "protein_g": pytest.approx(22.5),
        "carbs_g": pytest.approx(60),
        "fat_g": pytest.approx(22.5),
    }


def test_food_search_finds_open_food_facts_spaced_mchicken_serving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Search spelling variants find OFF's recorded 250-g Mc Chicken serving."""
    request = httpx.Request("POST", "https://search.openfoodfacts.org/search")
    search_queries: list[str] = []

    def fake_post(_url: str, **kwargs: object) -> httpx.Response:
        query = kwargs["json"]["q"]  # type: ignore[index]
        assert isinstance(query, str)
        search_queries.append(query)
        if query == "McDonalds Mc Chicken":
            hits = [
                {
                    "code": "1758049804446",
                    "product_name": "Mc Chicken - Mcdonalds",
                    "brands": ["Mcdonalds"],
                    "countries": "Ireland",
                    "serving_size": "250.0g",
                    "serving_quantity": 250,
                    "serving_quantity_unit": "g",
                    "nutriments": {
                        "energy-kcal_serving": 343,
                        "proteins_serving": 11,
                        "carbohydrates_serving": 38,
                        "fat_serving": 16,
                        "energy-kcal_100g": 137.2,
                        "proteins_100g": 4.4,
                        "carbohydrates_100g": 15.2,
                        "fat_100g": 6.4,
                    },
                }
            ]
        else:
            hits = [
                {
                    "code": "30044986792385739",
                    "product_name": "McDonald's, McChicken",
                    "serving_size": "100g",
                    "serving_quantity": 100,
                    "serving_quantity_unit": "g",
                    "nutriments": {
                        "energy-kcal_100g": 355,
                        "proteins_100g": 15,
                        "carbohydrates_100g": 40,
                        "fat_100g": 15,
                    },
                }
            ]
        return httpx.Response(200, request=request, json={"hits": hits})

    monkeypatch.setattr(nutrition.httpx, "post", fake_post)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.search_food_databases("McDonald's McChicken")

    assert search_queries == [
        "McDonald's McChicken",
        "McDonalds McChicken",
        "McDonalds Mc Chicken",
    ]
    assert result.providers == {"usda": "not_configured", "open_food_facts": "found"}
    assert result.candidates == [
        {
            "source_record_id": "1758049804446",
            "upc": "1758049804446",
            "name": "Mc Chicken - Mcdonalds",
            "brand": "Mcdonalds",
            "source": "open_food_facts",
            "country": "Ireland",
            "serving_size": "250.0g",
            "serving_weight_g": 250,
            "calories": pytest.approx(343),
            "protein_g": pytest.approx(11),
            "carbs_g": pytest.approx(38),
            "fat_g": pytest.approx(16),
        }
    ]


def test_food_search_hydrates_open_food_facts_hit_without_nutrients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Search hits without facts are completed from the full record and show market."""
    search_request = httpx.Request("POST", "https://search.openfoodfacts.org/search")
    detail_request = httpx.Request(
        "GET", "https://world.openfoodfacts.org/api/v3/product/2000000017631.json"
    )

    def fake_post(_url: str, **_kwargs: object) -> httpx.Response:
        return httpx.Response(
            200,
            request=search_request,
            json={
                "hits": [
                    {
                        "code": "2000000017631",
                        "product_name": "Mc Chicken",
                        "brands": ["McDonald's"],
                        "serving_size": "1 piece",
                    }
                ]
            },
        )

    def fake_get(url: str, **_kwargs: object) -> httpx.Response:
        assert url.endswith("/2000000017631.json")
        return httpx.Response(
            200,
            request=detail_request,
            json={
                "status": "success",
                "product": {
                    "code": "2000000017631",
                    "product_name": "Mc Chicken",
                    "brands": "McDonald's",
                    "countries": "France",
                    "serving_size": "1 sandwich (150 g)",
                    "serving_quantity": 150,
                    "serving_quantity_unit": "g",
                    "nutriments": {
                        "energy-kcal_100g": 300,
                        "proteins_100g": 12,
                        "carbohydrates_100g": 30,
                        "fat_100g": 12,
                    },
                },
            },
        )

    monkeypatch.setattr(nutrition.httpx, "post", fake_post)
    monkeypatch.setattr(nutrition.httpx, "get", fake_get)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.search_food_databases("Mc Chicken")

    assert result.providers["open_food_facts"] == "found"
    assert result.candidates == [
        {
            "source_record_id": "2000000017631",
            "upc": "2000000017631",
            "name": "Mc Chicken",
            "brand": "McDonald's",
            "source": "open_food_facts",
            "serving_size": "1 sandwich (150 g)",
            "serving_weight_g": 150,
            "calories": pytest.approx(450),
            "protein_g": pytest.approx(18),
            "carbs_g": pytest.approx(45),
            "fat_g": pytest.approx(18),
            "country": "France",
        }
    ]


def test_food_search_skips_open_food_facts_mass_only_servings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 100-g database record is not presented as one whole item."""
    request = httpx.Request("POST", "https://search.openfoodfacts.org/search")
    monkeypatch.setattr(
        nutrition.httpx,
        "post",
        lambda *_args, **_kwargs: httpx.Response(
            200,
            request=request,
            json={
                "hits": [
                    {
                        "code": "30044986792385739",
                        "product_name": "McDonald's, McChicken",
                        "serving_size": "100g",
                        "serving_quantity": 100,
                        "serving_quantity_unit": "g",
                        "nutriments": {
                            "energy-kcal_100g": 355,
                            "proteins_100g": 15,
                            "carbohydrates_100g": 40,
                            "fat_100g": 15,
                        },
                    }
                ]
            },
        ),
    )
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.search_food_databases("McDonald's McChicken")

    assert result.candidates == []
    assert result.providers["open_food_facts"] == "not_found"


def test_food_search_falls_back_when_usda_has_no_complete_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """USDA is tried first, but incomplete results allow an OFF database fallback."""
    urls: list[str] = []

    def fake_post(url: str, **_kwargs: object) -> httpx.Response:
        urls.append(url)
        if "nal.usda.gov" in url:
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "foods": [
                        {
                            "fdcId": 99,
                            "description": "Incomplete wine result",
                            "foodNutrients": [
                                {"nutrientName": "Energy", "unitName": "kcal", "value": 80}
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "hits": [
                    {
                        "code": "5012345678900",
                        "product_name": "Red wine",
                        "serving_size": "1 glass",
                        "nutriments": {
                            "energy-kcal_serving": 125,
                            "proteins_serving": 0,
                            "carbohydrates_serving": 4,
                            "fat_serving": 0,
                        },
                    }
                ]
            },
        )

    monkeypatch.setattr(nutrition.httpx, "post", fake_post)
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("test-key")),
    )

    result = nutrition.search_food_databases("wine")

    assert urls == [
        "https://api.nal.usda.gov/fdc/v1/foods/search",
        "https://search.openfoodfacts.org/search",
    ]
    assert result.providers == {"usda": "not_found", "open_food_facts": "found"}
    assert result.candidates[0]["source"] == "open_food_facts"


def test_food_search_skips_records_missing_any_macro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Incomplete provider records cannot be presented as loggable foods."""
    request = httpx.Request("POST", "https://search.openfoodfacts.org/search")
    monkeypatch.setattr(
        nutrition.httpx,
        "post",
        lambda *_args, **_kwargs: httpx.Response(
            200,
            request=request,
            json={
                "hits": [
                    {
                        "code": "1234567890123",
                        "product_name": "Incomplete product",
                        "nutriments": {
                            "energy-kcal_100g": 100,
                            "proteins_100g": 1,
                            "carbohydrates_100g": 2,
                        },
                    }
                ]
            },
        ),
    )
    monkeypatch.setattr(
        nutrition,
        "get_settings",
        lambda: SimpleNamespace(usda_api_key=SecretStr("")),
    )

    result = nutrition.search_food_databases("incomplete product")

    assert result.candidates == []
    assert result.providers["open_food_facts"] == "not_found"
