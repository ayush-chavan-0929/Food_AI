from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import app


def test_health_and_dashboard():
    with TestClient(app) as client:
        r = client.get("/api/v1/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        page = client.get("/")
        assert page.status_code == 200
        assert "FoodBridge AI" in page.text


def test_seeded_organisations_and_impact():
    with TestClient(app) as client:
        orgs = client.get("/api/v1/organisations").json()
        assert len(orgs) >= 8
        donors = [o for o in orgs if o["organisation_type"] == "donor"]
        recipients = [o for o in orgs if o["organisation_type"] == "recipient"]
        assert len(donors) >= 4
        assert len(recipients) >= 4

        impact = client.get("/api/v1/impact/summary").json()
        assert impact["verified_collected_kg"] > 0
        assert impact["contains_synthetic_data"] is True


def test_demand_forecasting_pipeline():
    with TestClient(app) as client:
        donors = client.get("/api/v1/organisations?org_type=donor").json()
        donor_id = donors[0]["organisation_id"]
        r = client.post(
            "/api/v1/forecasts",
            json={
                "donor_id": donor_id,
                "food_category": "prepared_meal",
                "horizon_days": 7,
                "model_name": "auto",
                "planned_quantity": 120.0,
            },
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert len(data["forecasts"]) == 7
        assert len(data["metrics"]) == 4
        assert data["train_rows"] > data["test_rows"] > 0
        assert data["forecasts"][0]["estimated_surplus"] is not None


def test_safety_validation_rules():
    with TestClient(app) as client:
        donors = client.get("/api/v1/organisations?org_type=donor").json()
        donor_id = donors[0]["organisation_id"]
        now = datetime.now(timezone.utc)

        # Ineligible: ambient dairy
        bad = client.post(
            "/api/v1/donations",
            json={
                "donor_id": donor_id,
                "title": "Test Ambient Milk",
                "food_category": "dairy",
                "quantity_available": 5,
                "unit": "kg",
                "prepared_at": (now - timedelta(hours=1)).isoformat(),
                "collection_deadline": (now + timedelta(hours=2)).isoformat(),
                "storage_condition": "ambient",
                "donor_confirmed_safe": True,
            },
        )
        assert bad.status_code == 201
        assert bad.json()["safety_review_status"] == "ineligible"

        # Requires review: donor confirmation missing
        rev = client.post(
            "/api/v1/donations",
            json={
                "donor_id": donor_id,
                "title": "Test Unconfirmed Meal",
                "food_category": "prepared_meal",
                "quantity_available": 10,
                "unit": "kg",
                "prepared_at": (now - timedelta(hours=0.5)).isoformat(),
                "collection_deadline": (now + timedelta(hours=2)).isoformat(),
                "storage_condition": "hot_held",
                "donor_confirmed_safe": False,
            },
        )
        assert rev.status_code == 201
        assert rev.json()["safety_review_status"] == "requires_review"

        # Eligible: valid hot_held meal with confirmation
        ok = client.post(
            "/api/v1/donations",
            json={
                "donor_id": donor_id,
                "title": "Test Safe Hot Meal",
                "food_category": "prepared_meal",
                "quantity_available": 10,
                "unit": "kg",
                "prepared_at": (now - timedelta(hours=0.5)).isoformat(),
                "collection_deadline": (now + timedelta(hours=2)).isoformat(),
                "storage_condition": "hot_held",
                "donor_confirmed_safe": True,
            },
        )
        assert ok.status_code == 201
        assert ok.json()["safety_review_status"] == "eligible"


def test_ortools_optimisation_and_collection_flow():
    with TestClient(app) as client:
        opt = client.post(
            "/api/v1/allocations/optimise",
            json={
                "method": "ortools_optimised",
                "max_distance_km": 25.0,
                "persist": False,
            },
        )
        assert opt.status_code == 200, opt.text
        data = opt.json()
        assert "OPTIMAL" in data["solver_status"] or "FEASIBLE" in data["solver_status"]
        assert data["total_allocated_kg"] > 0
        assert data["baseline_comparison"] is not None

        first = data["allocations"][0]
        before_impact = client.get("/api/v1/impact/summary").json()["verified_collected_kg"]

        sched = client.post(
            "/api/v1/collections",
            json={
                "donation_id": first["donation_id"],
                "recipient_id": first["recipient_id"],
                "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
                "quantity_scheduled_kg": first["allocated_kg"],
            },
        )
        assert sched.status_code == 201
        col_id = sched.json()["collection_id"]

        upd = client.patch(
            f"/api/v1/collections/{col_id}",
            json={"collection_status": "collected", "quantity_collected_kg": first["allocated_kg"]},
        )
        assert upd.status_code == 200
        assert upd.json()["collection_status"] == "collected"

        after_impact = client.get("/api/v1/impact/summary").json()["verified_collected_kg"]
        assert round(after_impact - before_impact, 2) == round(first["allocated_kg"], 2)


def test_gemini_assistant_endpoint():
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/assistant/explain",
            json={
                "prompt": "Summarize our current verified redistribution impact.",
                "context_type": "impact",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert len(body["reply"]) > 20
        assert "not a food safety certification" in body["disclaimer"].lower()
