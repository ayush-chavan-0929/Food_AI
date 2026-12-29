from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

FoodCategory = Literal[
    "prepared_meal",
    "bakery",
    "produce",
    "dairy",
    "packaged",
]

UnitType = Literal["kg", "portions", "items"]

StorageCondition = Literal["hot_held", "refrigerated", "frozen", "ambient"]

OrgType = Literal["donor", "recipient", "both"]


# ---- Organisations ----
class RecipientCapabilityIn(BaseModel):
    accepted_food_categories: list[str] = Field(
        default_factory=lambda: ["prepared_meal", "bakery", "produce", "packaged"]
    )
    storage_capabilities: list[str] = Field(
        default_factory=lambda: ["ambient", "refrigerated"]
    )
    maximum_capacity_kg: float = Field(gt=0)
    available_collection_windows: list[str] = Field(
        default_factory=lambda: ["09:00-13:00", "16:00-21:00"]
    )
    is_accepting: bool = True


class RecipientCapabilityOut(RecipientCapabilityIn):
    capability_id: int
    recipient_id: int
    current_committed_kg: float

    model_config = {"from_attributes": True}


class OrganisationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    organisation_type: OrgType
    category: str = "general"
    address: str = Field(min_length=3, max_length=400)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    contact_name: str = ""
    contact_phone: str = ""
    contact_email: str = ""
    operating_hours: str = "08:00-21:00"
    food_categories_handled: list[str] = Field(default_factory=list)
    capabilities: RecipientCapabilityIn | None = None


class OrganisationOut(BaseModel):
    organisation_id: int
    name: str
    organisation_type: str
    category: str
    address: str
    latitude: float
    longitude: float
    contact_name: str
    contact_phone: str
    contact_email: str
    operating_hours: str
    food_categories_handled: list[str]
    verification_status: str
    is_synthetic: bool
    created_at: datetime
    capabilities: RecipientCapabilityOut | None = None

    model_config = {"from_attributes": True}


# ---- Demand & Forecasting ----
class DemandRecordCreate(BaseModel):
    donor_id: int
    food_category: FoodCategory
    record_date: date
    quantity_prepared: float = Field(ge=0)
    quantity_sold: float = Field(ge=0)
    quantity_leftover: float | None = Field(default=None, ge=0)
    unit: UnitType = "kg"
    is_holiday: bool = False
    is_event: bool = False
    context_features: dict[str, Any] = Field(default_factory=dict)


class DemandRecordOut(BaseModel):
    record_id: int
    donor_id: int
    food_category: str
    record_date: date
    quantity_prepared: float
    quantity_sold: float
    quantity_leftover: float
    unit: str
    is_holiday: bool
    is_event: bool
    is_synthetic: bool

    model_config = {"from_attributes": True}


class ForecastRequest(BaseModel):
    donor_id: int
    food_category: FoodCategory = "prepared_meal"
    horizon_days: int = Field(default=7, ge=1, le=30)
    model_name: Literal[
        "auto",
        "seasonal_naive",
        "moving_average",
        "exponential_smoothing",
        "xgboost",
    ] = "auto"
    planned_quantity: float | None = Field(default=None, ge=0)


class ForecastPoint(BaseModel):
    forecast_date: date
    predicted_demand: float
    estimated_surplus: float | None = None
    lower_bound: float
    upper_bound: float


class ModelEvaluationMetric(BaseModel):
    model_name: str
    mae: float
    rmse: float
    wape: float


class ForecastResponse(BaseModel):
    forecast_id: int
    donor_id: int
    donor_name: str
    food_category: str
    unit: str
    selected_model: str
    model_version: str
    train_rows: int
    test_rows: int
    metrics: list[ModelEvaluationMetric]
    forecasts: list[ForecastPoint]
    history_tail: list[dict[str, Any]]
    notice: str


# ---- Donations & Safety ----
class DonationCreate(BaseModel):
    donor_id: int
    title: str = "Surplus food batch"
    food_category: FoodCategory
    quantity_available: float = Field(gt=0)
    estimated_surplus: float | None = Field(default=None, ge=0)
    unit: UnitType = "kg"
    prepared_at: datetime
    collection_deadline: datetime
    storage_condition: StorageCondition
    storage_details: str = ""
    donor_confirmed_safe: bool = False
    allergens: list[str] = Field(default_factory=list)


class SafetyValidationOut(BaseModel):
    donation_id: int
    safety_review_status: str
    reasons: list[str]
    disclaimer: str


class DonationOut(BaseModel):
    donation_id: int
    donor_id: int
    donor_name: str = ""
    title: str
    food_category: str
    quantity_available: float
    estimated_surplus: float | None
    unit: str
    quantity_kg: float
    prepared_at: datetime
    collection_deadline: datetime
    storage_condition: str
    storage_details: str
    donor_confirmed_safe: bool
    allergens: list[str]
    safety_review_status: str
    safety_reasons: list[str]
    donation_status: str
    is_synthetic: bool
    created_at: datetime

    model_config = {"from_attributes": True}


# ---- Matching & Optimisation ----
class MatchCandidateOut(BaseModel):
    match_id: int | None = None
    donation_id: int
    recipient_id: int
    recipient_name: str
    distance_km: float
    available_capacity_kg: float
    match_score: float
    proposed_quantity_kg: float
    allocation_method: str
    explanation: str


class OptimiseRequest(BaseModel):
    donation_ids: list[int] | None = None
    method: Literal["ortools_optimised", "nearest_baseline"] = "ortools_optimised"
    max_distance_km: float = Field(default=25.0, gt=0, le=200)
    persist: bool = True


class AllocationItem(BaseModel):
    donation_id: int
    donation_title: str
    donor_name: str
    recipient_id: int
    recipient_name: str
    distance_km: float
    allocated_kg: float
    urgency_hours_remaining: float
    explanation: str


class OptimiseResponse(BaseModel):
    method: str
    solver_status: str
    total_eligible_donations: int
    total_available_kg: float
    total_allocated_kg: float
    unallocated_kg: float
    allocation_rate_pct: float
    average_distance_km: float
    total_objective_cost: float
    allocations: list[AllocationItem]
    baseline_comparison: dict[str, Any] | None = None


# ---- Collections ----
class CollectionCreate(BaseModel):
    donation_id: int
    recipient_id: int
    scheduled_at: datetime
    quantity_scheduled_kg: float = Field(gt=0)
    confirmation_notes: str = ""


class CollectionUpdate(BaseModel):
    collection_status: Literal[
        "scheduled", "collected", "partially_collected", "rejected", "expired"
    ]
    quantity_collected_kg: float | None = Field(default=None, ge=0)
    collected_at: datetime | None = None
    confirmation_notes: str | None = None


class CollectionOut(BaseModel):
    collection_id: int
    donation_id: int
    donation_title: str = ""
    recipient_id: int
    recipient_name: str = ""
    scheduled_at: datetime
    collected_at: datetime | None
    quantity_scheduled_kg: float
    quantity_collected_kg: float
    collection_status: str
    confirmation_notes: str
    created_at: datetime

    model_config = {"from_attributes": True}


# ---- Gemini AI Assistant ----
class AssistantRequest(BaseModel):
    prompt: str = Field(min_length=2, max_length=2000)
    context_type: Literal["general", "forecast", "allocation", "impact"] = "general"


class AssistantResponse(BaseModel):
    reply: str
    provider: str
    model: str
    used_fallback: bool
    disclaimer: str
