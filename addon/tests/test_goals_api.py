"""Goal planning, profile isolation, and check-in API tests."""

from collections.abc import Generator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from calorie_tracker.database import Base, get_session
from calorie_tracker.main import app

TEST_ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSession = sessionmaker(bind=TEST_ENGINE, expire_on_commit=False)


@pytest.fixture(autouse=True)
def database() -> Generator[None, None, None]:
    """Create and clean an isolated schema for every test."""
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


def weight_goal(
    *,
    method: str = "calculated",
    current_weight_kg: float = 90,
    target_weight_kg: float = 80,
    **overrides: object,
) -> dict[str, object]:
    """Build a valid weight goal request."""
    data: dict[str, object] = {
        "current_weight_kg": current_weight_kg,
        "target_weight_kg": target_weight_kg,
        "pace_kg_per_week": 0.5,
        "method": method,
        "manual_calorie_target_kcal": 1750 if method == "manual" else None,
        "age_years": 40 if method == "calculated" else None,
        "height_cm": 175 if method == "calculated" else None,
        "sex_parameter": "male" if method == "calculated" else None,
        "activity_level": 1.6 if method == "calculated" else None,
        "adult_confirmed": True,
        "not_pregnant_or_breastfeeding": True,
    }
    data.update(overrides)
    return data


def protein_goal(
    *,
    goal_type: str = "build_muscle",
    weight_basis: str = "current",
    weight_kg: float = 90,
    **overrides: object,
) -> dict[str, object]:
    """Build a valid protein-support goal request."""
    data: dict[str, object] = {
        "goal_type": goal_type,
        "weight_basis": weight_basis,
        "weight_kg": weight_kg,
        "protein_target_g": None,
    }
    data.update(overrides)
    return data


def test_calculated_preview_does_not_save_goal_or_change_targets(client: TestClient) -> None:
    """A calculation is a read-only preview and uses the dynamic model."""
    response = client.post(
        "/api/v1/goals/preview",
        headers=auth(),
        json=weight_goal(),
    )

    assert response.status_code == 200
    assert response.json()["calorie_target_kcal"] == 2160
    assert response.json()["duration_days"] == 140
    assert response.json()["source"].startswith("Hall KD et al.")
    assert client.get("/api/v1/goals/current", headers=auth()).json()["goals"] == []
    assert client.get("/api/v1/me", headers=auth()).json()["calorie_target"] == 2000


def test_manual_preview_preserves_user_selected_target(client: TestClient) -> None:
    """Manual calorie entry remains a non-model path."""
    response = client.post(
        "/api/v1/goals/preview",
        headers=auth(),
        json=weight_goal(method="manual"),
    )

    assert response.status_code == 200
    assert response.json()["method"] == "manual"
    assert response.json()["calorie_target_kcal"] == 1750
    assert response.json()["projected_weight_kg"] is None
    assert "not a model prediction" in response.json()["model_note"]
    assert response.json()["source"] is None

    created = client.post("/api/v1/goals", headers=auth(), json=weight_goal(method="manual"))
    assert created.status_code == 201
    current = client.get("/api/v1/goals/current", headers=auth()).json()
    assert current["goals"][0]["baseline_maintenance_kcal"] is None


def test_one_active_goal_per_domain_and_profiles_are_isolated(client: TestClient) -> None:
    """Weight and protein goals coexist, but duplicate active domains are rejected."""
    first = client.post("/api/v1/goals", headers=auth(), json=weight_goal())
    duplicate_weight = client.post(
        "/api/v1/goals", headers=auth(), json=weight_goal(method="manual")
    )
    protein = client.post(
        "/api/v1/goals/protein", headers=auth(), json=protein_goal()
    )
    duplicate_protein = client.post(
        "/api/v1/goals/protein", headers=auth(), json=protein_goal(goal_type="retain_muscle")
    )
    other_user = client.post(
        "/api/v1/goals",
        headers=auth("user-2"),
        json=weight_goal(method="manual"),
    )
    active = client.get("/api/v1/goals/current", headers=auth())

    assert first.status_code == 201
    assert duplicate_weight.status_code == 409
    assert protein.status_code == 201
    assert protein.json()["goal_domain"] == "protein"
    assert protein.json()["goal_type"] == "build_muscle"
    assert duplicate_protein.status_code == 409
    assert other_user.status_code == 201
    assert {entry["goal"]["goal_domain"] for entry in active.json()["goals"]} == {
        "weight",
        "protein",
    }


def test_protein_goal_preview_is_editable_and_does_not_change_profile(
    client: TestClient,
) -> None:
    """Protein preview calculates from the selected basis but never writes targets."""
    preview = client.post(
        "/api/v1/goals/protein/preview",
        headers=auth(),
        json=protein_goal(weight_basis="goal_reference", weight_kg=80),
    )
    custom = client.post(
        "/api/v1/goals/protein/preview",
        headers=auth(),
        json=protein_goal(weight_kg=80, protein_target_g=145),
    )

    assert preview.status_code == 200
    assert preview.json()["weight_basis"] == "goal_reference"
    assert preview.json()["calculated_target_g"] == 128
    assert preview.json()["protein_target_g"] == 128
    assert "not a measurement or guarantee" in preview.json()["model_note"]
    assert custom.status_code == 200
    assert custom.json()["calculated_target_g"] == 128
    assert custom.json()["protein_target_g"] == 145
    assert client.get("/api/v1/me", headers=auth()).json()["protein_target_g"] == 100
    created = client.post(
        "/api/v1/goals/protein",
        headers=auth(),
        json=protein_goal(weight_kg=80, protein_target_g=145),
    )
    assert created.status_code == 201
    assert created.json()["goal_data"]["protein_target_g"] == 145
    assert client.get("/api/v1/me", headers=auth()).json()["protein_target_g"] == 100


def test_completing_protein_goal_preserves_active_weight_goal(client: TestClient) -> None:
    """Ending a protein goal releases only the protein-domain slot."""
    weight = client.post("/api/v1/goals", headers=auth(), json=weight_goal())
    protein = client.post(
        "/api/v1/goals/protein", headers=auth(), json=protein_goal()
    )

    completed = client.post(
        f"/api/v1/goals/{protein.json()['id']}/complete",
        headers=auth(),
    )
    active = client.get("/api/v1/goals/current", headers=auth()).json()["goals"]

    assert weight.status_code == 201
    assert protein.status_code == 201
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    assert [entry["goal"]["goal_domain"] for entry in active] == ["weight"]


def test_protein_goal_preview_requires_authentication(client: TestClient) -> None:
    """Protein goal preview uses the same trusted Home Assistant user context."""
    response = client.post(
        "/api/v1/goals/protein/preview",
        json=protein_goal(),
    )

    assert response.status_code == 401


def test_checkins_upsert_and_recalculate_for_owner(client: TestClient) -> None:
    """A new check-in updates only its profile and refreshes the plan proposal."""
    created = client.post("/api/v1/goals", headers=auth(), json=weight_goal())
    assert created.status_code == 201
    measured_on = date.today().isoformat()
    endpoint = f"/api/v1/goals/{created.json()['id']}/check-ins"
    first = client.put(
        endpoint,
        headers=auth(),
        json={"measured_on": measured_on, "weight_kg": 89},
    )
    corrected = client.put(
        endpoint,
        headers=auth(),
        json={"measured_on": measured_on, "weight_kg": 88.8},
    )
    current = client.get("/api/v1/goals/current", headers=auth()).json()
    another_user = client.get("/api/v1/goals/current", headers=auth("user-2")).json()
    active_weight = next(
        entry for entry in current["goals"] if entry["goal"]["goal_domain"] == "weight"
    )

    assert first.status_code == 200
    assert corrected.status_code == 200
    assert corrected.json()["weight_kg"] == 88.8
    assert len(active_weight["check_ins"]) == 1
    assert active_weight["latest_plan"]["calorie_target_kcal"] is not None
    assert active_weight["baseline_maintenance_kcal"] == pytest.approx(
        (9.99 * 88.8 + 6.25 * 175 - 4.92 * 40 + 5) * 1.6
    )
    assert another_user["goals"] == []


def test_goal_can_be_cancelled_before_replacement(client: TestClient) -> None:
    """Cancellation preserves history and frees the single active-goal slot."""
    first = client.post("/api/v1/goals", headers=auth(), json=weight_goal())
    cancelled = client.delete(f"/api/v1/goals/{first.json()['id']}", headers=auth())
    replacement = client.post("/api/v1/goals", headers=auth(), json=weight_goal(method="manual"))

    assert first.status_code == 201
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert replacement.status_code == 201


def test_goal_can_be_completed_before_replacement(client: TestClient) -> None:
    """Completion releases the active-goal slot without deleting the record."""
    first = client.post("/api/v1/goals", headers=auth(), json=weight_goal())
    completed = client.post(
        f"/api/v1/goals/{first.json()['id']}/complete", headers=auth()
    )
    replacement = client.post("/api/v1/goals", headers=auth(), json=weight_goal(method="manual"))

    assert first.status_code == 201
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    assert replacement.status_code == 201


def test_pregnancy_or_breastfeeding_is_outside_v1_weight_loss_scope(
    client: TestClient,
) -> None:
    """A self-reported ineligible state cannot create even a manual weight-loss goal."""
    response = client.post(
        "/api/v1/goals",
        headers=auth(),
        json=weight_goal(method="manual", not_pregnant_or_breastfeeding=False),
    )

    assert response.status_code == 422
    assert "not available during pregnancy or breastfeeding" in response.json()["detail"][0]["msg"]


def test_model_rejects_underweight_target(client: TestClient) -> None:
    """The calculated path follows the reference planner's BMI scope warning."""
    response = client.post(
        "/api/v1/goals/preview",
        headers=auth(),
        json=weight_goal(current_weight_kg=60, target_weight_kg=55),
    )

    assert response.status_code == 422
    assert "below BMI 18.5" in response.json()["detail"]
