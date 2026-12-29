from __future__ import annotations

import io
from datetime import datetime, timezone

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.database import get_db
from app.ml.forecasting import run_demand_forecast
from app.models.entities import (
    CollectionRecord,
    DemandForecast,
    Donation,
    DonationMatch,
    FoodDemandRecord,
    Organisation,
    RecipientCapability,
)
from app.schemas.api_schemas import (
    AssistantRequest,
    AssistantResponse,
    CollectionCreate,
    CollectionOut,
    CollectionUpdate,
    DemandRecordCreate,
    DemandRecordOut,
    DonationCreate,
    DonationOut,
    ForecastRequest,
    ForecastResponse,
    MatchCandidateOut,
    OptimiseRequest,
    OptimiseResponse,
    OrganisationCreate,
    OrganisationOut,
    SafetyValidationOut,
)
from app.services.gemini_assistant import generate_assistant_reply
from app.services.impact import calculate_impact_summary
from app.services.matching import (
    rank_recipients_for_donation,
    run_nearest_baseline,
    run_ortools_optimisation,
)
from app.services.safety import validate_donation_safety
from app.services.seed_data import seed_database_if_empty
from app.utils.geo import to_kg

router = APIRouter(prefix="/api/v1", tags=["FoodBridge AI"])

SAFETY_DISCLAIMER = (
    "This rule engine is a decision-support filter only and does NOT certify food safety. "
    "Donors remain responsible for accurate handling information, and recipients must inspect "
    "and may reject unsuitable donations."
)


def _donation_to_out(d: Donation) -> DonationOut:
    return DonationOut(
        donation_id=d.donation_id,
        donor_id=d.donor_id,
        donor_name=d.donor.name if d.donor else "",
        title=d.title,
        food_category=d.food_category,
        quantity_available=d.quantity_available,
        estimated_surplus=d.estimated_surplus,
        unit=d.unit,
        quantity_kg=d.quantity_kg,
        prepared_at=d.prepared_at,
        collection_deadline=d.collection_deadline,
        storage_condition=d.storage_condition,
        storage_details=d.storage_details,
        donor_confirmed_safe=d.donor_confirmed_safe,
        allergens=d.allergens or [],
        safety_review_status=d.safety_review_status,
        safety_reasons=d.safety_reasons or [],
        donation_status=d.donation_status,
        is_synthetic=d.is_synthetic,
        created_at=d.created_at,
    )


def _collection_to_out(c: CollectionRecord) -> CollectionOut:
    return CollectionOut(
        collection_id=c.collection_id,
        donation_id=c.donation_id,
        donation_title=c.donation.title if c.donation else "",
        recipient_id=c.recipient_id,
        recipient_name=c.recipient.name if c.recipient else "",
        scheduled_at=c.scheduled_at,
        collected_at=c.collected_at,
        quantity_scheduled_kg=c.quantity_scheduled_kg,
        quantity_collected_kg=c.quantity_collected_kg,
        collection_status=c.collection_status,
        confirmation_notes=c.confirmation_notes,
        created_at=c.created_at,
    )


# ---- Health & Meta ----
@router.get("/health")
def health_check():
    settings = get_settings()
    return {
        "status": "ok",
        "app": settings.app_name,
        "gemini_configured": bool(settings.gemini_api_key.strip()),
        "gemini_model": settings.gemini_model,
    }


@router.post("/demo/seed")
def seed_demo(db: Session = Depends(get_db)):
    result = seed_database_if_empty(db, force=False)
    return {"status": "ok", "details": result}


# ---- Organisations ----
@router.post("/organisations", response_model=OrganisationOut, status_code=201)
def create_organisation(payload: OrganisationCreate, db: Session = Depends(get_db)):
    org = Organisation(
        name=payload.name,
        organisation_type=payload.organisation_type,
        category=payload.category,
        address=payload.address,
        latitude=payload.latitude,
        longitude=payload.longitude,
        contact_name=payload.contact_name,
        contact_phone=payload.contact_phone,
        contact_email=payload.contact_email,
        operating_hours=payload.operating_hours,
        food_categories_handled=payload.food_categories_handled,
        verification_status="verified",
        is_synthetic=False,
    )
    db.add(org)
    db.flush()

    if payload.organisation_type in ("recipient", "both") and payload.capabilities:
        cap = RecipientCapability(
            recipient_id=org.organisation_id,
            **payload.capabilities.model_dump(),
        )
        db.add(cap)

    db.commit()
    db.refresh(org)
    return org


@router.get("/organisations", response_model=list[OrganisationOut])
def list_organisations(
    org_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    q = db.query(Organisation).options(joinedload(Organisation.capabilities))
    if org_type == "donor":
        q = q.filter(Organisation.organisation_type.in_(["donor", "both"]))
    elif org_type == "recipient":
        q = q.filter(Organisation.organisation_type.in_(["recipient", "both"]))
    return q.order_by(Organisation.organisation_id.asc()).all()


# ---- Demand Records ----
@router.post("/demand/records", response_model=DemandRecordOut, status_code=201)
def create_demand_record(payload: DemandRecordCreate, db: Session = Depends(get_db)):
    donor = db.get(Organisation, payload.donor_id)
    if not donor:
        raise HTTPException(status_code=404, detail="Donor organisation not found.")
    leftover = (
        payload.quantity_leftover
        if payload.quantity_leftover is not None
        else max(0.0, payload.quantity_prepared - payload.quantity_sold)
    )
    rec = FoodDemandRecord(
        donor_id=payload.donor_id,
        food_category=payload.food_category,
        record_date=payload.record_date,
        quantity_prepared=payload.quantity_prepared,
        quantity_sold=payload.quantity_sold,
        quantity_leftover=round(leftover, 2),
        unit=payload.unit,
        is_holiday=payload.is_holiday,
        is_event=payload.is_event,
        context_features=payload.context_features,
        is_synthetic=False,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


@router.get("/demand/records", response_model=list[DemandRecordOut])
def list_demand_records(
    donor_id: int | None = None,
    food_category: str | None = None,
    limit: int = Query(default=120, le=500),
    db: Session = Depends(get_db),
):
    q = db.query(FoodDemandRecord)
    if donor_id:
        q = q.filter(FoodDemandRecord.donor_id == donor_id)
    if food_category:
        q = q.filter(FoodDemandRecord.food_category == food_category)
    return q.order_by(FoodDemandRecord.record_date.desc()).limit(limit).all()


@router.post("/demand/upload-csv")
async def upload_demand_csv(
    donor_id: int = Query(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    donor = db.get(Organisation, donor_id)
    if not donor:
        raise HTTPException(status_code=404, detail="Donor organisation not found.")
    raw = await file.read()
    try:
        df = pd.read_csv(io.BytesIO(raw))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid CSV file: {exc}")

    required = {"record_date", "food_category", "quantity_prepared", "quantity_sold"}
    missing = required - set(df.columns)
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"CSV missing required columns: {sorted(missing)}",
        )

    inserted = 0
    for _, row in df.iterrows():
        prepared = float(row["quantity_prepared"])
        sold = float(row["quantity_sold"])
        leftover = (
            float(row["quantity_leftover"])
            if "quantity_leftover" in df.columns and pd.notna(row["quantity_leftover"])
            else max(0.0, prepared - sold)
        )
        rec = FoodDemandRecord(
            donor_id=donor_id,
            food_category=str(row["food_category"]),
            record_date=pd.to_datetime(row["record_date"]).date(),
            quantity_prepared=prepared,
            quantity_sold=sold,
            quantity_leftover=round(leftover, 2),
            unit=str(row.get("unit", "kg")) if pd.notna(row.get("unit", "kg")) else "kg",
            is_holiday=bool(row.get("is_holiday", False)),
            is_event=bool(row.get("is_event", False)),
            is_synthetic=False,
        )
        db.add(rec)
        inserted += 1
    db.commit()
    return {"status": "ok", "inserted_rows": inserted}


# ---- Forecasting ----
@router.post("/forecasts", response_model=ForecastResponse)
def generate_forecast(payload: ForecastRequest, db: Session = Depends(get_db)):
    donor = db.get(Organisation, payload.donor_id)
    if not donor:
        raise HTTPException(status_code=404, detail="Donor organisation not found.")

    records = (
        db.query(FoodDemandRecord)
        .filter(
            FoodDemandRecord.donor_id == payload.donor_id,
            FoodDemandRecord.food_category == payload.food_category,
        )
        .order_by(FoodDemandRecord.record_date.asc())
        .all()
    )
    if not records:
        # Fallback to all categories for this donor if selected category has no records yet
        records = (
            db.query(FoodDemandRecord)
            .filter(FoodDemandRecord.donor_id == payload.donor_id)
            .order_by(FoodDemandRecord.record_date.asc())
            .all()
        )
    if not records:
        raise HTTPException(
            status_code=404,
            detail="No historical demand records found for this donor. Upload CSV or add records first.",
        )

    unit = records[-1].unit
    df = pd.DataFrame(
        [
            {
                "record_date": r.record_date,
                "quantity_sold": r.quantity_sold,
                "quantity_prepared": r.quantity_prepared,
                "quantity_leftover": r.quantity_leftover,
                "is_holiday": r.is_holiday,
                "is_event": r.is_event,
            }
            for r in records
        ]
    )

    result = run_demand_forecast(
        records_df=df,
        horizon_days=payload.horizon_days,
        requested_model=payload.model_name,
        planned_quantity=payload.planned_quantity,
    )

    first_point = result["forecasts"][0]
    persisted = DemandForecast(
        donor_id=payload.donor_id,
        food_category=payload.food_category,
        forecast_date=first_point["forecast_date"],
        predicted_demand=first_point["predicted_demand"],
        unit=unit,
        model_name=result["selected_model"],
        model_version=result["model_version"],
        metrics_json={"metrics": result["metrics"], "horizon_days": payload.horizon_days},
    )
    db.add(persisted)
    db.commit()
    db.refresh(persisted)

    is_synth = any(r.is_synthetic for r in records)
    notice = (
        "Forecast evaluated with chronological train/test split (no random shuffling). "
        + ("NOTE: Input history includes clearly labelled synthetic pilot data." if is_synth else "")
    ).strip()

    return ForecastResponse(
        forecast_id=persisted.forecast_id,
        donor_id=donor.organisation_id,
        donor_name=donor.name,
        food_category=payload.food_category,
        unit=unit,
        selected_model=result["selected_model"],
        model_version=result["model_version"],
        train_rows=result["train_rows"],
        test_rows=result["test_rows"],
        metrics=result["metrics"],
        forecasts=result["forecasts"],
        history_tail=result["history_tail"],
        notice=notice,
    )


@router.get("/forecasts/{forecast_id}")
def get_forecast(forecast_id: int, db: Session = Depends(get_db)):
    fc = db.get(DemandForecast, forecast_id)
    if not fc:
        raise HTTPException(status_code=404, detail="Forecast not found.")
    return {
        "forecast_id": fc.forecast_id,
        "donor_id": fc.donor_id,
        "food_category": fc.food_category,
        "forecast_date": fc.forecast_date,
        "predicted_demand": fc.predicted_demand,
        "unit": fc.unit,
        "model_name": fc.model_name,
        "model_version": fc.model_version,
        "metrics_json": fc.metrics_json,
        "created_at": fc.created_at,
    }


# ---- Donations & Safety ----
@router.post("/donations", response_model=DonationOut, status_code=201)
def create_donation(payload: DonationCreate, db: Session = Depends(get_db)):
    donor = db.get(Organisation, payload.donor_id)
    if not donor:
        raise HTTPException(status_code=404, detail="Donor organisation not found.")

    qty_kg = to_kg(payload.quantity_available, payload.unit)
    don = Donation(
        donor_id=payload.donor_id,
        title=payload.title,
        food_category=payload.food_category,
        quantity_available=payload.quantity_available,
        estimated_surplus=payload.estimated_surplus,
        unit=payload.unit,
        quantity_kg=qty_kg,
        prepared_at=payload.prepared_at,
        collection_deadline=payload.collection_deadline,
        storage_condition=payload.storage_condition,
        storage_details=payload.storage_details,
        donor_confirmed_safe=payload.donor_confirmed_safe,
        allergens=payload.allergens,
        is_synthetic=False,
    )
    status, reasons = validate_donation_safety(don)
    don.safety_review_status = status
    don.safety_reasons = reasons

    db.add(don)
    db.commit()
    db.refresh(don)
    don.donor = donor
    return _donation_to_out(don)


@router.get("/donations", response_model=list[DonationOut])
def list_donations(
    status: str | None = None,
    safety_status: str | None = None,
    db: Session = Depends(get_db),
):
    q = db.query(Donation).options(joinedload(Donation.donor))
    if status:
        q = q.filter(Donation.donation_status == status)
    if safety_status:
        q = q.filter(Donation.safety_review_status == safety_status)
    donations = q.order_by(Donation.created_at.desc()).all()
    return [_donation_to_out(d) for d in donations]


@router.post("/donations/{donation_id}/validate", response_model=SafetyValidationOut)
def revalidate_donation(donation_id: int, db: Session = Depends(get_db)):
    don = db.get(Donation, donation_id)
    if not don:
        raise HTTPException(status_code=404, detail="Donation not found.")
    status, reasons = validate_donation_safety(don)
    don.safety_review_status = status
    don.safety_reasons = reasons
    db.commit()
    return SafetyValidationOut(
        donation_id=don.donation_id,
        safety_review_status=status,
        reasons=reasons,
        disclaimer=SAFETY_DISCLAIMER,
    )


# ---- Matching & Optimisation ----
@router.post("/donations/{donation_id}/match", response_model=list[MatchCandidateOut])
def match_single_donation(donation_id: int, db: Session = Depends(get_db)):
    don = (
        db.query(Donation)
        .options(joinedload(Donation.donor))
        .filter(Donation.donation_id == donation_id)
        .first()
    )
    if not don:
        raise HTTPException(status_code=404, detail="Donation not found.")
    if don.safety_review_status != "eligible":
        raise HTTPException(
            status_code=400,
            detail=(
                f"Donation is '{don.safety_review_status}' and cannot be matched automatically. "
                "Resolve safety eligibility rules first."
            ),
        )

    recipients = (
        db.query(Organisation)
        .options(joinedload(Organisation.capabilities))
        .filter(Organisation.organisation_type.in_(["recipient", "both"]))
        .all()
    )
    settings = get_settings()
    candidates = rank_recipients_for_donation(
        don, recipients, max_distance_km=settings.max_match_distance_km
    )

    out: list[MatchCandidateOut] = []
    for c in candidates:
        m = DonationMatch(
            donation_id=don.donation_id,
            recipient_id=c["recipient_id"],
            distance_km=c["distance_km"],
            match_score=c["match_score"],
            proposed_quantity_kg=c["proposed_quantity_kg"],
            allocation_method=c["allocation_method"],
            match_status="proposed",
            explanation=c["explanation"],
        )
        db.add(m)
        db.flush()
        out.append(MatchCandidateOut(match_id=m.match_id, **c))
    db.commit()
    return out


@router.post("/allocations/optimise", response_model=OptimiseResponse)
def optimise_allocations(payload: OptimiseRequest, db: Session = Depends(get_db)):
    dq = (
        db.query(Donation)
        .options(joinedload(Donation.donor))
        .filter(
            Donation.safety_review_status == "eligible",
            Donation.donation_status.in_(["available", "pending_acceptance"]),
        )
    )
    if payload.donation_ids:
        dq = dq.filter(Donation.donation_id.in_(payload.donation_ids))
    donations = dq.all()

    recipients = (
        db.query(Organisation)
        .options(joinedload(Organisation.capabilities))
        .filter(Organisation.organisation_type.in_(["recipient", "both"]))
        .all()
    )

    baseline = run_nearest_baseline(donations, recipients, max_distance_km=payload.max_distance_km)
    if payload.method == "nearest_baseline":
        result = baseline
        comparison = None
    else:
        result = run_ortools_optimisation(
            donations, recipients, max_distance_km=payload.max_distance_km
        )
        comparison = {
            "baseline_method": "nearest_baseline",
            "baseline_allocated_kg": baseline["total_allocated_kg"],
            "baseline_avg_distance_km": baseline["average_distance_km"],
            "baseline_objective_cost": baseline["total_objective_cost"],
            "allocated_delta_kg": round(
                result["total_allocated_kg"] - baseline["total_allocated_kg"], 2
            ),
            "distance_delta_km": round(
                result["average_distance_km"] - baseline["average_distance_km"], 2
            ),
        }

    if payload.persist and result["allocations"]:
        for alloc in result["allocations"]:
            db.add(
                DonationMatch(
                    donation_id=alloc["donation_id"],
                    recipient_id=alloc["recipient_id"],
                    distance_km=alloc["distance_km"],
                    match_score=100.0 if payload.method == "ortools_optimised" else 75.0,
                    proposed_quantity_kg=alloc["allocated_kg"],
                    allocation_method=payload.method,
                    match_status="proposed",
                    explanation=alloc["explanation"],
                )
            )
        db.commit()

    return OptimiseResponse(**result, baseline_comparison=comparison)


# ---- Collections ----
@router.post("/collections", response_model=CollectionOut, status_code=201)
def schedule_collection(payload: CollectionCreate, db: Session = Depends(get_db)):
    don = db.get(Donation, payload.donation_id)
    if not don:
        raise HTTPException(status_code=404, detail="Donation not found.")
    rec = (
        db.query(Organisation)
        .options(joinedload(Organisation.capabilities))
        .filter(Organisation.organisation_id == payload.recipient_id)
        .first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Recipient organisation not found.")

    col = CollectionRecord(
        donation_id=don.donation_id,
        recipient_id=rec.organisation_id,
        scheduled_at=payload.scheduled_at,
        quantity_scheduled_kg=payload.quantity_scheduled_kg,
        quantity_collected_kg=0.0,
        collection_status="scheduled",
        confirmation_notes=payload.confirmation_notes,
    )
    don.donation_status = "scheduled"
    if rec.capabilities:
        rec.capabilities.current_committed_kg = round(
            rec.capabilities.current_committed_kg + payload.quantity_scheduled_kg, 2
        )

    db.add(col)
    db.commit()
    db.refresh(col)
    col.donation = don
    col.recipient = rec
    return _collection_to_out(col)


@router.get("/collections", response_model=list[CollectionOut])
def list_collections(db: Session = Depends(get_db)):
    cols = (
        db.query(CollectionRecord)
        .options(joinedload(CollectionRecord.donation), joinedload(CollectionRecord.recipient))
        .order_by(CollectionRecord.created_at.desc())
        .all()
    )
    return [_collection_to_out(c) for c in cols]


@router.patch("/collections/{collection_id}", response_model=CollectionOut)
def update_collection(
    collection_id: int, payload: CollectionUpdate, db: Session = Depends(get_db)
):
    col = (
        db.query(CollectionRecord)
        .options(
            joinedload(CollectionRecord.donation),
            joinedload(CollectionRecord.recipient).joinedload(Organisation.capabilities),
        )
        .filter(CollectionRecord.collection_id == collection_id)
        .first()
    )
    if not col:
        raise HTTPException(status_code=404, detail="Collection record not found.")

    old_status = col.collection_status
    col.collection_status = payload.collection_status

    if payload.quantity_collected_kg is not None:
        col.quantity_collected_kg = payload.quantity_collected_kg
    elif payload.collection_status == "collected" and col.quantity_collected_kg == 0:
        col.quantity_collected_kg = col.quantity_scheduled_kg

    if payload.collected_at is not None:
        col.collected_at = payload.collected_at
    elif payload.collection_status in ("collected", "partially_collected"):
        col.collected_at = datetime.now(timezone.utc)

    if payload.confirmation_notes is not None:
        col.confirmation_notes = payload.confirmation_notes

    if col.donation:
        col.donation.donation_status = payload.collection_status

    # Release committed capacity when closed
    if (
        old_status == "scheduled"
        and payload.collection_status != "scheduled"
        and col.recipient
        and col.recipient.capabilities
    ):
        col.recipient.capabilities.current_committed_kg = round(
            max(0.0, col.recipient.capabilities.current_committed_kg - col.quantity_scheduled_kg),
            2,
        )

    db.commit()
    db.refresh(col)
    return _collection_to_out(col)


# ---- Impact ----
@router.get("/impact/summary")
def get_impact_summary(db: Session = Depends(get_db)):
    return calculate_impact_summary(db)


# ---- Optional Gemini Free-Tier AI Assistant ----
@router.post("/assistant/explain", response_model=AssistantResponse)
def ask_assistant(payload: AssistantRequest, db: Session = Depends(get_db)):
    impact = calculate_impact_summary(db)
    eligible_count = (
        db.query(Donation)
        .filter(
            Donation.safety_review_status == "eligible",
            Donation.donation_status == "available",
        )
        .count()
    )
    total_donations = db.query(Donation).count()
    context = {
        "counts": {
            "donors": impact["organisation_counts"]["donors"],
            "recipients": impact["organisation_counts"]["recipients"],
            "donations": total_donations,
            "eligible_donations": eligible_count,
        },
        "impact": {
            "verified_collected_kg": impact["verified_collected_kg"],
            "estimated_meals_equivalent": impact["estimated_meals_equivalent"],
            "completion_rate_pct": impact["completion_rate_pct"],
            "contains_synthetic_data": impact["contains_synthetic_data"],
        },
    }
    res = generate_assistant_reply(payload.prompt, context, payload.context_type)
    return AssistantResponse(**res)
