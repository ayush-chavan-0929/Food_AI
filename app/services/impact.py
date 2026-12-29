"""Impact calculation separating verified collections from estimated equivalents."""

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import CollectionRecord, Donation, Organisation


def calculate_impact_summary(db: Session) -> dict:
    settings = get_settings()

    collections = db.query(CollectionRecord).all()
    donations = db.query(Donation).all()
    orgs = db.query(Organisation).all()

    verified_collected_kg = sum(
        c.quantity_collected_kg
        for c in collections
        if c.collection_status in ("collected", "partially_collected")
    )
    total_scheduled_kg = sum(c.quantity_scheduled_kg for c in collections)
    completed_count = sum(
        1 for c in collections if c.collection_status in ("collected", "partially_collected")
    )
    rejected_count = sum(1 for c in collections if c.collection_status == "rejected")
    expired_count = sum(1 for c in collections if c.collection_status == "expired")
    total_closed = completed_count + rejected_count + expired_count

    completion_rate = (completed_count / len(collections) * 100.0) if collections else 0.0
    rejection_expiry_rate = (
        ((rejected_count + expired_count) / total_closed * 100.0) if total_closed else 0.0
    )

    synthetic_present = any(d.is_synthetic for d in donations) or any(o.is_synthetic for o in orgs)

    by_category: dict[str, float] = {}
    for c in collections:
        if c.collection_status in ("collected", "partially_collected"):
            cat = c.donation.food_category if c.donation else "other"
            by_category[cat] = round(by_category.get(cat, 0.0) + c.quantity_collected_kg, 2)

    status_counts: dict[str, int] = {}
    for d in donations:
        status_counts[d.donation_status] = status_counts.get(d.donation_status, 0) + 1

    return {
        "verified_collected_kg": round(verified_collected_kg, 2),
        "total_scheduled_kg": round(total_scheduled_kg, 2),
        "estimated_meals_equivalent": round(
            verified_collected_kg * settings.meals_per_kg_estimate, 1
        ),
        "estimated_co2e_avoided_kg": round(
            verified_collected_kg * settings.co2_kg_per_kg_food_estimate, 2
        ),
        "estimation_assumptions": {
            "meals_per_kg": settings.meals_per_kg_estimate,
            "co2e_kg_per_kg_food": settings.co2_kg_per_kg_food_estimate,
            "note": (
                "Estimated meal and CO2e figures are illustrative conversions based on "
                "configurable assumptions; verified_collected_kg is summed only from "
                "confirmed collection records."
            ),
        },
        "collection_counts": {
            "total": len(collections),
            "completed": completed_count,
            "scheduled": sum(1 for c in collections if c.collection_status == "scheduled"),
            "rejected": rejected_count,
            "expired": expired_count,
        },
        "completion_rate_pct": round(completion_rate, 1),
        "rejection_expiry_rate_pct": round(rejection_expiry_rate, 1),
        "verified_by_category_kg": by_category,
        "donation_status_counts": status_counts,
        "organisation_counts": {
            "donors": sum(1 for o in orgs if o.organisation_type in ("donor", "both")),
            "recipients": sum(1 for o in orgs if o.organisation_type in ("recipient", "both")),
        },
        "contains_synthetic_data": synthetic_present,
    }
