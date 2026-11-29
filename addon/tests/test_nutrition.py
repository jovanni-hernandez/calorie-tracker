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
    assert result.facts["calories"] == 60
    assert result.facts["protein_g"] == 3
    assert result.facts["carbs_g"] == 8
    assert result.facts["fat_g"] == 2
    assert result.providers == {
        "usda": "not_configured",
        "open_food_facts": "found",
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


def test_food_search_uses_open_food_facts_as_database_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OFF's current Search-a-licious response is normalized to its serving."""
    request = httpx.Request("POST", "https://search.openfoodfacts.org/search")
    calls: list[str] = []

    def fake_post(url: str, **kwargs: object) -> httpx.Response:
        calls.append(url)
        if "nal.usda.gov" in url:
            raise AssertionError("USDA must not be called without an API key")
        assert kwargs["json"]["q"] == "wine"  # type: ignore[index]
        return httpx.Response(
            200,
            request=request,
            json={
                "hits": [
                    {
                        "code": "5012345678900",
                        "product_name": "Red wine",
                        "brands": ["Example Winery"],
                        "serving_size": "100 g",
                        "nutriments": {
                            "energy-kcal_100g": 83,
                            "proteins_100g": 0.1,
                            "carbohydrates_100g": 2.6,
                            "fat_100g": 0,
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

    result = nutrition.search_food_databases("small glass of wine")

    assert calls == ["https://search.openfoodfacts.org/search"]
    assert result.providers == {"usda": "not_configured", "open_food_facts": "found"}
    assert result.candidates[0] == {
        "source_record_id": "5012345678900",
        "upc": "5012345678900",
        "name": "Red wine",
        "brand": "Example Winery",
        "source": "open_food_facts",
        "serving_size": "100 g",
        "serving_weight_g": 100,
        "calories": pytest.approx(83),
        "protein_g": pytest.approx(0.1),
        "carbs_g": pytest.approx(2.6),
        "fat_g": pytest.approx(0),
    }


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
                        "nutriments": {
                            "energy-kcal_100g": 83,
                            "proteins_100g": 0,
                            "carbohydrates_100g": 2.6,
                            "fat_100g": 0,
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
