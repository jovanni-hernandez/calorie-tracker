"""API authorization, profile isolation, and barcode-cache tests."""

from collections.abc import Generator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from calorie_tracker.database import Base, get_session
from calorie_tracker.main import app
from calorie_tracker.models import BarcodeCache, Product
from calorie_tracker.nutrition import BarcodeLookupResult, FoodSearchResult
from calorie_tracker.service import lookup_or_cache

TEST_ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSession = sessionmaker(bind=TEST_ENGINE, expire_on_commit=False)


@pytest.fixture(autouse=True)
def database() -> Generator[None, None, None]:
    """Create and clean the isolated schema for every test."""
    Base.metadata.create_all(TEST_ENGINE)
    yield
    Base.metadata.drop_all(TEST_ENGINE)


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    """Create an isolated API client and database for each test."""

    def override_session() -> Generator[Session, None, None]:
        with TestSession() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def auth(user_id: str = "user-1") -> dict[str, str]:
    """Return the trusted integration headers used by test requests."""
    return {
        "X-API-Token": "unit-test-token",
        "X-HA-User-ID": user_id,
        "X-HA-User-Name": user_id,
    }


def test_authenticated_user_scoped_meals(client: TestClient) -> None:
    """A user's meal list never returns another profile's entries."""
    product_response = client.post(
        "/api/v1/products",
        headers=auth(),
        json={
            "upc": "012345678905",
            "name": "Test bar",
            "source": "label",
            "serving_size": "1 bar",
            "serving_weight_g": 40,
            "calories": 180,
            "protein_g": 8,
            "carbs_g": 24,
            "fat_g": 6,
        },
    )
    assert product_response.status_code == 201
    product_id = product_response.json()["id"]
    meal_response = client.post(
        "/api/v1/meals",
        headers=auth("user-1"),
        json={
            "product_id": product_id,
            "consumed_at": datetime.now(UTC).isoformat(),
            "amount_mode": "servings",
            "amount": 1,
        },
    )
    assert meal_response.status_code == 201
    date = datetime.now(UTC).date().isoformat()
    other_user_meals = client.get(f"/api/v1/meals?date={date}", headers=auth("user-2"))
    assert other_user_meals.status_code == 200
    assert other_user_meals.json() == []


def test_exercise_adjustment_preferences_default_off_and_persist(
    client: TestClient,
) -> None:
    """The optional feature defaults off and saves only the user's chosen sensor."""
    initial = client.get("/api/v1/me", headers=auth())
    assert initial.status_code == 200
    assert initial.json()["exercise_adjustment_enabled"] is False
    assert initial.json()["exercise_burn_entity_id"] is None

    updated = client.put(
        "/api/v1/me/targets",
        headers=auth(),
        json={
            "calorie_target": 2000,
            "protein_target_g": 100,
            "carbs_target_g": 250,
            "fat_target_g": 70,
            "exercise_adjustment_enabled": True,
            "exercise_burn_entity_id": "sensor.daily_total_burned",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["exercise_adjustment_enabled"] is True
    assert updated.json()["exercise_burn_entity_id"] == "sensor.daily_total_burned"

    # Older clients that omit the new preferences must not silently reset them.
    legacy_update = client.put(
        "/api/v1/me/targets",
        headers=auth(),
        json={
            "calorie_target": 2100,
            "protein_target_g": 110,
            "carbs_target_g": 260,
            "fat_target_g": 75,
        },
    )
    assert legacy_update.status_code == 200
    assert legacy_update.json()["exercise_adjustment_enabled"] is True
    assert legacy_update.json()["exercise_burn_entity_id"] == "sensor.daily_total_burned"


def test_exercise_sensor_must_be_a_sensor_entity(client: TestClient) -> None:
    """A selected energy source must use a Home Assistant sensor entity ID."""
    response = client.put(
        "/api/v1/me/targets",
        headers=auth(),
        json={
            "calorie_target": 2000,
            "protein_target_g": 100,
            "carbs_target_g": 250,
            "fat_target_g": 70,
            "exercise_burn_entity_id": "binary_sensor.daily_total_burned",
        },
    )
    assert response.status_code == 422


def test_exercise_adjustment_flag_rejects_null(client: TestClient) -> None:
    """The persisted opt-in flag cannot be cleared to a database-invalid null."""
    response = client.put(
        "/api/v1/me/targets",
        headers=auth(),
        json={
            "calorie_target": 2000,
            "protein_target_g": 100,
            "carbs_target_g": 250,
            "fat_target_g": 70,
            "exercise_adjustment_enabled": None,
        },
    )
    assert response.status_code == 422


def test_missing_api_token_is_rejected_when_configured(client: TestClient) -> None:
    """A configured token remains mandatory on authenticated API routes."""
    response = client.get(
        "/api/v1/me",
        headers={"X-HA-User-ID": "user-1"},
    )
    assert response.status_code == 401


def test_food_search_requires_authentication(client: TestClient) -> None:
    """Database search uses the same trusted HA integration authorization."""
    response = client.post("/api/v1/products/search", json={"query": "wine"})
    assert response.status_code == 401


def test_food_search_returns_provider_candidates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search passes the user phrase to the database provider and returns status."""
    from calorie_tracker import main

    def fake_search(query: str) -> FoodSearchResult:
        assert query == "small glass of wine"
        return FoodSearchResult(
            candidates=[
                {
                    "source_record_id": "12345",
                    "upc": None,
                    "name": "Red wine",
                    "brand": "Example",
                    "source": "usda",
                    "serving_size": "1 glass",
                    "serving_weight_g": 150,
                    "calories": 125,
                    "protein_g": 0,
                    "carbs_g": 4,
                    "fat_g": 0,
                }
            ],
            providers={"usda": "found", "open_food_facts": "not_checked"},
        )

    monkeypatch.setattr(main, "search_food_databases", fake_search)
    response = client.post(
        "/api/v1/products/search",
        headers=auth(),
        json={"query": "small glass of wine"},
    )

    assert response.status_code == 200
    assert response.json()["candidates"][0]["serving_size"] == "1 glass"
    assert response.json()["providers"]["usda"] == "found"


def test_selected_search_result_is_saved_and_reused(client: TestClient) -> None:
    """A selected database record is stored once for logging and future search."""
    candidate = {
        "source_record_id": "food-record-123",
        "upc": None,
        "name": "Plain yogurt",
        "brand": None,
        "source": "usda",
        "serving_size": "1 cup",
        "serving_weight_g": 245,
        "calories": 149,
        "protein_g": 8.5,
        "carbs_g": 11.4,
        "fat_g": 8,
    }

    first = client.post(
        "/api/v1/products/search/select", headers=auth(), json=candidate
    )
    second = client.post(
        "/api/v1/products/search/select", headers=auth(), json=candidate
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    catalog = client.get("/api/v1/products?q=yogurt", headers=auth())
    assert [product["name"] for product in catalog.json()] == ["Plain yogurt"]


def test_selected_search_refreshes_stale_100g_product_without_changing_meal(
    client: TestClient,
) -> None:
    """A new whole-serving record refreshes the catalog, not logged nutrition."""
    source_record_id = "mcdouble-record-1"
    original = {
        "source_record_id": source_record_id,
        "upc": "012345678905",
        "name": "McDouble",
        "brand": "McDonald's",
        "source": "open_food_facts",
        "country": "United States",
        "serving_size": "100 g",
        "serving_weight_g": 100,
        "calories": 250,
        "protein_g": 12,
        "carbs_g": 30,
        "fat_g": 10,
    }
    first = client.post(
        "/api/v1/products/search/select", headers=auth(), json=original
    )
    assert first.status_code == 200
    product_id = first.json()["id"]

    meal = client.post(
        "/api/v1/meals",
        headers=auth(),
        json={
            "product_id": product_id,
            "consumed_at": datetime.now(UTC).isoformat(),
            "amount_mode": "servings",
            "amount": 1,
        },
    )
    assert meal.status_code == 201
    assert meal.json()["calories"] == 250

    still_stale = client.post(
        "/api/v1/products/search/select",
        headers=auth(),
        json={**original, "calories": 999},
    )
    assert still_stale.status_code == 200
    assert still_stale.json()["serving_size"] == "100 g"
    assert still_stale.json()["calories"] == 250

    refreshed = {
        **original,
        "serving_size": "1 sandwich (167 g)",
        "serving_weight_g": 167,
        "calories": 400,
        "protein_g": 22,
        "carbs_g": 34,
        "fat_g": 20,
    }
    selected_again = client.post(
        "/api/v1/products/search/select", headers=auth(), json=refreshed
    )
    assert selected_again.status_code == 200
    assert selected_again.json()["id"] == product_id
    assert selected_again.json()["serving_size"] == "1 sandwich (167 g)"
    assert selected_again.json()["calories"] == 400

    meals = client.get(
        f"/api/v1/meals?date={datetime.now(UTC).date().isoformat()}",
        headers=auth(),
    )
    assert meals.status_code == 200
    assert meals.json()[0]["calories"] == 250


def test_selected_search_does_not_refresh_non_100g_product(client: TestClient) -> None:
    """Only the known bare-100-g stale case is eligible for catalog refresh."""
    original = {
        "source_record_id": "whole-serving-record",
        "upc": None,
        "name": "McDouble",
        "brand": "McDonald's",
        "source": "open_food_facts",
        "serving_size": "1 sandwich (167 g)",
        "serving_weight_g": 167,
        "calories": 400,
        "protein_g": 22,
        "carbs_g": 34,
        "fat_g": 20,
    }
    first = client.post(
        "/api/v1/products/search/select", headers=auth(), json=original
    )
    changed = client.post(
        "/api/v1/products/search/select",
        headers=auth(),
        json={**original, "serving_size": "1 sandwich (170 g)", "calories": 420},
    )

    assert first.status_code == changed.status_code == 200
    assert changed.json()["serving_size"] == "1 sandwich (167 g)"
    assert changed.json()["calories"] == 400


def test_tokenless_mode_accepts_local_requests(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With token auth disabled, local callers can use API routes without a token."""
    from calorie_tracker.config import get_settings

    monkeypatch.setenv("CALORIE_API_TOKEN", "")
    get_settings.cache_clear()
    try:
        response = client.get(
            "/api/v1/me",
            headers={"X-HA-User-ID": "tokenless-user"},
        )
        sensor_response = client.get("/api/v1/profiles")
        assert response.status_code == 200
        assert sensor_response.status_code == 200
    finally:
        get_settings.cache_clear()


def test_barcode_cache_avoids_repeated_provider_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated UPC scans reuse a stored mapping instead of calling providers."""
    from calorie_tracker import service

    calls = 0

    def fake_lookup(barcode: str) -> BarcodeLookupResult:
        nonlocal calls
        calls += 1
        return BarcodeLookupResult(
            facts={
                "name": "Cached snack",
                "brand": "Example",
                "source": "usda",
                "serving_size": "1 pack",
                "serving_weight_g": 30,
                "calories": 120,
                "protein_g": 3,
                "carbs_g": 20,
                "fat_g": 4,
            },
            providers={"usda": "found", "open_food_facts": "not_checked"},
        )

    monkeypatch.setattr(service, "lookup_barcode", fake_lookup)
    with TestSession() as session:
        first = lookup_or_cache(session, "012345678905")
        second = lookup_or_cache(session, "012345678905")
        assert first.product is not None and second.product is not None
        assert first.product.id == second.product.id
        assert second.providers == {"usda": "found", "open_food_facts": "not_checked"}
        assert calls == 1


def test_legacy_usda_product_is_refreshed_and_marked_as_per_serving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Old USDA per-100-g cache entries refresh once before reuse."""
    from calorie_tracker import service

    calls = 0

    def fake_lookup(_barcode: str) -> BarcodeLookupResult:
        nonlocal calls
        calls += 1
        return BarcodeLookupResult(
            facts={
                "name": "Strawberry yogurt drink",
                "brand": "Chobani",
                "source": "open_food_facts",
                "serving_size": "1 bottle (296 mL)",
                "serving_weight_g": 296,
                "calories": 170,
                "protein_g": 20,
                "carbs_g": 14,
                "fat_g": 3,
            },
            providers={"usda": "found", "open_food_facts": "found"},
        )

    monkeypatch.setattr(service, "lookup_barcode", fake_lookup)
    with TestSession() as session:
        product = Product(
            upc="818290017710",
            name="Strawberry yogurt drink",
            source="usda",
            lookup_status="found",
            serving_size="1 Bottle",
            serving_weight_g=None,
            calories=57.4,
            protein_g=6.76,
            carbs_g=4.73,
            fat_g=1.01,
            updated_at=datetime.now(UTC),
            nutrition_basis=service.LEGACY_NUTRITION_BASIS,
        )
        session.add(product)
        session.flush()
        session.add(
            BarcodeCache(
                upc="818290017710",
                status="found",
                product_id=product.id,
                checked_at=datetime.now(UTC),
                provider_statuses={"usda": "found", "open_food_facts": "not_checked"},
            )
        )
        session.commit()

        refreshed = lookup_or_cache(session, "818290017710")
        reused = lookup_or_cache(session, "818290017710")

        assert refreshed.product is not None
        assert refreshed.product.calories == 170
        assert refreshed.product.protein_g == 20
        assert refreshed.product.nutrition_basis == "serving"
        assert reused.product is not None and reused.product.id == refreshed.product.id
        assert calls == 1


def test_not_found_barcode_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    """A UPC with no provider match is also cached to prevent repeat requests."""
    from calorie_tracker import service

    calls = 0

    def fake_lookup(_barcode: str) -> BarcodeLookupResult:
        nonlocal calls
        calls += 1
        return BarcodeLookupResult(
            facts=None,
            providers={"usda": "not_configured", "open_food_facts": "not_found"},
        )

    monkeypatch.setattr(service, "lookup_barcode", fake_lookup)
    with TestSession() as session:
        first = lookup_or_cache(session, "000000000000")
        second = lookup_or_cache(session, "000000000000")
        assert first.product is None and second.product is None
        assert second.providers == {"usda": "not_configured", "open_food_facts": "not_found"}
        assert calls == 1
        assert session.query(BarcodeCache).count() == 1


def test_lookup_api_returns_provider_diagnostics(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frontend can explain which nutrition providers did not find a UPC."""
    from calorie_tracker import service

    monkeypatch.setattr(
        service,
        "lookup_barcode",
        lambda _barcode: BarcodeLookupResult(
            facts=None,
            providers={"usda": "not_configured", "open_food_facts": "not_found"},
        ),
    )
    response = client.get(
        "/api/v1/products/lookup/details?upc=051000281081",
        headers=auth(),
    )
    assert response.status_code == 200
    assert response.json() == {
        "product": None,
        "providers": {"usda": "not_configured", "open_food_facts": "not_found"},
    }


def test_legacy_lookup_response_remains_compatible(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing frontends can continue consuming the original product-or-null shape."""
    from calorie_tracker import service

    monkeypatch.setattr(
        service,
        "lookup_barcode",
        lambda _barcode: BarcodeLookupResult(
            facts=None,
            providers={"usda": "not_configured", "open_food_facts": "not_found"},
        ),
    )
    response = client.get(
        "/api/v1/products/lookup?upc=051000281081",
        headers=auth(),
    )
    assert response.status_code == 200
    assert response.json() is None
