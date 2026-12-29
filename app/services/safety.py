"""Deterministic food-safety eligibility rule engine.

IMPORTANT: This module is a configurable decision-support filter only.
It does NOT certify food safety. Donors remain responsible for food handling
and accuracy, and recipients must inspect and may reject any donation.
"""

from datetime import datetime, timezone

from app.core.config import get_settings
from app.models.entities import Donation

ALLOWED_STORAGE_BY_CATEGORY = {
    "prepared_meal": {"hot_held", "refrigerated", "frozen"},
    "dairy": {"refrigerated", "frozen"},
    "produce": {"ambient", "refrigerated"},
    "bakery": {"ambient", "refrigerated", "frozen"},
    "packaged": {"ambient", "refrigerated", "frozen"},
}


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def validate_donation_safety(
    donation: Donation, now: datetime | None = None
) -> tuple[str, list[str]]:
    """Return (safety_review_status, reasons).

    Statuses:
    - eligible: Passes all configured rules AND donor confirmed safe handling.
    - requires_review: Missing confirmation or non-critical ambiguity.
    - ineligible: Expired, invalid window, or unsafe storage condition.
    """
    settings = get_settings()
    current = _as_utc(now or datetime.now(timezone.utc))
    prepared = _as_utc(donation.prepared_at)
    deadline = _as_utc(donation.collection_deadline)

    reasons: list[str] = []
    ineligible = False
    requires_review = False

    max_hours_map = {
        "prepared_meal": settings.max_collection_window_hours_prepared,
        "bakery": settings.max_collection_window_hours_bakery,
        "produce": settings.max_collection_window_hours_produce,
        "dairy": settings.max_collection_window_hours_dairy,
        "packaged": settings.max_collection_window_hours_packaged,
    }

    if donation.food_category not in ALLOWED_STORAGE_BY_CATEGORY:
        ineligible = True
        reasons.append(f"Unsupported food category: {donation.food_category}.")
    else:
        allowed_storage = ALLOWED_STORAGE_BY_CATEGORY[donation.food_category]
        if donation.storage_condition not in allowed_storage:
            ineligible = True
            reasons.append(
                f"Storage condition '{donation.storage_condition}' is not permitted for "
                f"'{donation.food_category}'. Allowed: {sorted(allowed_storage)}."
            )

    if deadline <= current:
        ineligible = True
        reasons.append("Collection deadline has already passed.")

    if deadline <= prepared:
        ineligible = True
        reasons.append("Collection deadline must be after preparation time.")

    if prepared > current:
        requires_review = True
        reasons.append("Preparation time is in the future; please verify timestamp.")

    window_hours = (deadline - prepared).total_seconds() / 3600.0
    max_hours = max_hours_map.get(donation.food_category, 4)
    # Allow longer windows for frozen prepared food
    if donation.food_category == "prepared_meal" and donation.storage_condition == "frozen":
        max_hours = max(max_hours, 72)

    if window_hours > max_hours:
        ineligible = True
        reasons.append(
            f"Collection window ({window_hours:.1f} h) exceeds configured maximum "
            f"({max_hours} h) for '{donation.food_category}' ({donation.storage_condition})."
        )

    if donation.quantity_kg <= 0:
        ineligible = True
        reasons.append("Available quantity must be greater than zero.")

    if not donation.donor_confirmed_safe:
        requires_review = True
        reasons.append(
            "Donor has not confirmed safe handling, storage temperature, and accurate metadata."
        )

    if ineligible:
        return "ineligible", reasons
    if requires_review:
        return "requires_review", reasons

    hours_left = (deadline - current).total_seconds() / 3600.0
    reasons.append(
        f"Passes configured rules ({hours_left:.1f} h remaining, storage: {donation.storage_condition}). "
        "Recipient inspection on pickup is still required."
    )
    return "eligible", reasons
