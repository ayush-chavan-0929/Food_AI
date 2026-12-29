"""Clearly labelled synthetic pilot dataset generator for FoodBridge AI.

All seeded organisations, historical demand records, donations, and collections
are marked with `is_synthetic=True`. Do NOT report synthetic figures as real-world impact.
"""

from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.entities import (
    CollectionRecord,
    Donation,
    FoodDemandRecord,
    Organisation,
    RecipientCapability,
)
from app.services.safety import validate_donation_safety


def seed_database_if_empty(db: Session, force: bool = False) -> dict[str, int]:
    """Populate realistic clearly-labelled synthetic pilot data if DB is empty."""
    if not force and db.query(Organisation).count() > 0:
        return {"skipped": 1}

    rng = random.Random(42)
    now = datetime.now(timezone.utc)
    today = date.today()

    donors_spec = [
        {
            "name": "GreenBite Campus Cafeteria",
            "category": "cafeteria",
            "address": "Koramangala 4th Block, Bengaluru",
            "lat": 12.9352,
            "lon": 77.6245,
            "cats": ["prepared_meal", "bakery", "produce"],
            "hours": "07:30-21:00",
        },
        {
            "name": "SpiceRoute Hotel Kitchen",
            "category": "hotel",
            "address": "Indiranagar 100ft Rd, Bengaluru",
            "lat": 12.9719,
            "lon": 77.6412,
            "cats": ["prepared_meal", "bakery", "dairy"],
            "hours": "06:30-23:00",
        },
        {
            "name": "FreshMart Local Grocer",
            "category": "retailer",
            "address": "Jayanagar 3rd Block, Bengaluru",
            "lat": 12.9279,
            "lon": 77.5833,
            "cats": ["produce", "packaged", "dairy"],
            "hours": "08:00-22:00",
        },
        {
            "name": "Harmony Hostel Mess",
            "category": "hostel",
            "address": "BTM Layout 2nd Stage, Bengaluru",
            "lat": 12.9166,
            "lon": 77.6101,
            "cats": ["prepared_meal", "bakery"],
            "hours": "07:00-21:30",
        },
    ]

    recipients_spec = [
        {
            "name": "Asha Community Kitchen",
            "category": "community_kitchen",
            "address": "HSR Layout Sector 2, Bengaluru",
            "lat": 12.9121,
            "lon": 77.6446,
            "accepted": ["prepared_meal", "bakery", "produce", "packaged"],
            "storage": ["hot_held", "refrigerated", "ambient"],
            "cap": 65.0,
            "windows": ["11:00-14:00", "17:30-21:30"],
        },
        {
            "name": "Sneha Shelter Home",
            "category": "shelter",
            "address": "Ejipura Main Rd, Bengaluru",
            "lat": 12.9462,
            "lon": 77.6288,
            "accepted": ["prepared_meal", "bakery", "dairy"],
            "storage": ["hot_held", "refrigerated"],
            "cap": 40.0,
            "windows": ["12:00-15:00", "18:00-21:00"],
        },
        {
            "name": "Karuna Food Bank",
            "category": "ngo",
            "address": "JP Nagar Phase 2, Bengaluru",
            "lat": 12.9063,
            "lon": 77.5857,
            "accepted": ["produce", "packaged", "bakery", "dairy"],
            "storage": ["ambient", "refrigerated", "frozen"],
            "cap": 90.0,
            "windows": ["09:00-18:00"],
        },
        {
            "name": "Umeed Youth Care Trust",
            "category": "ngo",
            "address": "Ulsoor Lake Rd, Bengaluru",
            "lat": 12.9817,
            "lon": 77.6286,
            "accepted": ["prepared_meal", "produce", "packaged", "bakery"],
            "storage": ["hot_held", "ambient", "refrigerated"],
            "cap": 50.0,
            "windows": ["11:30-15:00", "18:00-22:00"],
        },
    ]

    donors: list[Organisation] = []
    for d in donors_spec:
        org = Organisation(
            name=d["name"],
            organisation_type="donor",
            category=d["category"],
            address=d["address"],
            latitude=d["lat"],
            longitude=d["lon"],
            contact_name="Site Manager",
            contact_phone="+91-90000-00000",
            contact_email="demo@foodbridge.local",
            operating_hours=d["hours"],
            food_categories_handled=d["cats"],
            verification_status="verified",
            is_synthetic=True,
        )
        db.add(org)
        donors.append(org)

    recipients: list[Organisation] = []
    for r in recipients_spec:
        org = Organisation(
            name=r["name"],
            organisation_type="recipient",
            category=r["category"],
            address=r["address"],
            latitude=r["lat"],
            longitude=r["lon"],
            contact_name="Coordinator",
            contact_phone="+91-90000-00001",
            contact_email="ngo@foodbridge.local",
            operating_hours=", ".join(r["windows"]),
            food_categories_handled=r["accepted"],
            verification_status="verified",
            is_synthetic=True,
        )
        db.add(org)
        db.flush()
        cap = RecipientCapability(
            recipient_id=org.organisation_id,
            accepted_food_categories=r["accepted"],
            storage_capabilities=r["storage"],
            maximum_capacity_kg=r["cap"],
            current_committed_kg=0.0,
            available_collection_windows=r["windows"],
            is_accepting=True,
        )
        db.add(cap)
        recipients.append(org)

    db.flush()

    # 90 days of clearly labelled synthetic demand records per donor/primary category
    demand_count = 0
    for idx, donor in enumerate(donors):
        base_demand = [85.0, 110.0, 70.0, 95.0][idx]
        primary_cat = donor.food_categories_handled[0]
        for day_offset in range(90, 0, -1):
            d_date = today - timedelta(days=day_offset)
            dow = d_date.weekday()
            weekend_factor = 0.72 if (donor.category == "cafeteria" and dow >= 5) else (1.18 if dow >= 5 else 1.0)
            seasonal = 1.0 + 0.08 * math.sin(2 * math.pi * day_offset / 30.0)
            is_holiday = (day_offset % 29 == 0)
            is_event = (day_offset % 17 == 0)
            event_boost = 1.25 if is_event else (0.75 if is_holiday else 1.0)

            expected_sold = base_demand * weekend_factor * seasonal * event_boost
            sold = round(max(10.0, expected_sold + rng.gauss(0, 7.5)), 1)
            buffer_pct = rng.uniform(0.08, 0.24)
            prepared = round(sold * (1.0 + buffer_pct), 1)
            leftover = round(max(0.0, prepared - sold), 1)

            db.add(
                FoodDemandRecord(
                    donor_id=donor.organisation_id,
                    food_category=primary_cat,
                    record_date=d_date,
                    quantity_prepared=prepared,
                    quantity_sold=sold,
                    quantity_leftover=leftover,
                    unit="kg",
                    is_holiday=is_holiday,
                    is_event=is_event,
                    context_features={"source": "synthetic_pilot_generator"},
                    is_synthetic=True,
                )
            )
            demand_count += 1

    # Active surplus donations (ready for matching & OR-Tools optimisation)
    donation_specs = [
        (donors[0], "Lunch Veg Pulao & Dal", "prepared_meal", 22.0, "kg", -1.0, 2.5, "hot_held", True),
        (donors[1], "Buffet Chapati & Curry Trays", "prepared_meal", 28.0, "kg", -0.5, 3.0, "hot_held", True),
        (donors[1], "Assorted Breakfast Pastries", "bakery", 12.0, "kg", -2.0, 7.0, "ambient", True),
        (donors[2], "Fresh Tomatoes & Leafy Greens", "produce", 35.0, "kg", -4.0, 14.0, "refrigerated", True),
        (donors[2], "Dry Lentils & Packaged Rice", "packaged", 40.0, "kg", -6.0, 48.0, "ambient", True),
        (donors[3], "Evening Khichdi Surplus", "prepared_meal", 18.0, "kg", -0.5, 2.0, "hot_held", False),  # requires_review
        (donors[0], "Unrefrigerated Dairy Batch", "dairy", 8.0, "kg", -1.0, 6.0, "ambient", True),  # ineligible
    ]

    for donor, title, cat, qty, unit, prep_h, dead_h, storage, confirmed in donation_specs:
        don = Donation(
            donor_id=donor.organisation_id,
            title=title,
            food_category=cat,
            quantity_available=qty,
            estimated_surplus=round(qty * 0.92, 1),
            unit=unit,
            quantity_kg=qty,
            prepared_at=now + timedelta(hours=prep_h),
            collection_deadline=now + timedelta(hours=dead_h),
            storage_condition=storage,
            storage_details="Synthetic pilot demo batch",
            donor_confirmed_safe=confirmed,
            allergens=["gluten"] if cat == "bakery" else [],
            is_synthetic=True,
        )
        status, reasons = validate_donation_safety(don, now=now)
        don.safety_review_status = status
        don.safety_reasons = reasons
        db.add(don)

    # Historical verified collection records so impact dashboard has meaningful demo data
    past_specs = [
        (donors[0], recipients[0], "prepared_meal", 19.5, 19.5, "collected", 6),
        (donors[1], recipients[1], "prepared_meal", 24.0, 22.0, "partially_collected", 4),
        (donors[2], recipients[2], "produce", 31.0, 31.0, "collected", 3),
        (donors[2], recipients[2], "packaged", 28.0, 28.0, "collected", 2),
        (donors[3], recipients[3], "bakery", 11.0, 11.0, "collected", 1),
        (donors[0], recipients[1], "prepared_meal", 9.0, 0.0, "expired", 5),
    ]
    for donor, recip, cat, sched_kg, coll_kg, status, days_ago in past_specs:
        past_don = Donation(
            donor_id=donor.organisation_id,
            title=f"Past {cat.replace('_', ' ').title()} Batch",
            food_category=cat,
            quantity_available=sched_kg,
            estimated_surplus=sched_kg,
            unit="kg",
            quantity_kg=sched_kg,
            prepared_at=now - timedelta(days=days_ago, hours=3),
            collection_deadline=now - timedelta(days=days_ago),
            storage_condition="refrigerated" if cat in ("prepared_meal", "dairy") else "ambient",
            storage_details="Synthetic historical record",
            donor_confirmed_safe=True,
            safety_review_status="eligible",
            safety_reasons=["Historical synthetic batch"],
            donation_status=status,
            is_synthetic=True,
        )
        db.add(past_don)
        db.flush()
        db.add(
            CollectionRecord(
                donation_id=past_don.donation_id,
                recipient_id=recip.organisation_id,
                scheduled_at=now - timedelta(days=days_ago, hours=1),
                collected_at=(now - timedelta(days=days_ago)) if coll_kg > 0 else None,
                quantity_scheduled_kg=sched_kg,
                quantity_collected_kg=coll_kg,
                collection_status=status,
                confirmation_notes="Synthetic pilot record — not real-world impact.",
            )
        )

    db.commit()
    return {
        "donors": len(donors),
        "recipients": len(recipients),
        "demand_records": demand_count,
        "donations": len(donation_specs) + len(past_specs),
    }
