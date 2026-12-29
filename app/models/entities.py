from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Organisation(Base):
    """Donor, recipient (NGO/shelter), or dual-role organisation."""

    __tablename__ = "organisations"

    organisation_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    organisation_type: Mapped[str] = mapped_column(
        String(30), nullable=False, index=True
    )  # donor | recipient | both
    category: Mapped[str] = mapped_column(
        String(80), default="general"
    )  # cafeteria | restaurant | hotel | hostel | ngo | shelter | community_kitchen
    address: Mapped[str] = mapped_column(String(400), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    contact_phone: Mapped[str] = mapped_column(String(40), default="")
    contact_email: Mapped[str] = mapped_column(String(160), default="")
    operating_hours: Mapped[str] = mapped_column(String(120), default="08:00-21:00")
    food_categories_handled: Mapped[list] = mapped_column(JSON, default=list)
    verification_status: Mapped[str] = mapped_column(
        String(30), default="verified"
    )  # pending | verified | suspended
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    demand_records: Mapped[list["FoodDemandRecord"]] = relationship(
        back_populates="donor", cascade="all, delete-orphan"
    )
    forecasts: Mapped[list["DemandForecast"]] = relationship(
        back_populates="donor", cascade="all, delete-orphan"
    )
    donations: Mapped[list["Donation"]] = relationship(
        back_populates="donor", cascade="all, delete-orphan"
    )
    capabilities: Mapped["RecipientCapability | None"] = relationship(
        back_populates="recipient", uselist=False, cascade="all, delete-orphan"
    )


class FoodDemandRecord(Base):
    """Historical demand and leftover log per donor, date, and food category."""

    __tablename__ = "food_demand_records"

    record_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    donor_id: Mapped[int] = mapped_column(
        ForeignKey("organisations.organisation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    food_category: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    record_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    quantity_prepared: Mapped[float] = mapped_column(Float, nullable=False)
    quantity_sold: Mapped[float] = mapped_column(Float, nullable=False)
    quantity_leftover: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="kg")  # kg | portions | items
    is_holiday: Mapped[bool] = mapped_column(Boolean, default=False)
    is_event: Mapped[bool] = mapped_column(Boolean, default=False)
    context_features: Mapped[dict] = mapped_column(JSON, default=dict)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    donor: Mapped[Organisation] = relationship(back_populates="demand_records")


class DemandForecast(Base):
    """Persisted forecast outputs with model metadata and evaluation metrics."""

    __tablename__ = "demand_forecasts"

    forecast_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    donor_id: Mapped[int] = mapped_column(
        ForeignKey("organisations.organisation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    food_category: Mapped[str] = mapped_column(String(60), nullable=False)
    forecast_date: Mapped[date] = mapped_column(Date, nullable=False)
    predicted_demand: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(20), default="kg")
    model_name: Mapped[str] = mapped_column(String(60), nullable=False)
    model_version: Mapped[str] = mapped_column(String(40), default="v1.0")
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    donor: Mapped[Organisation] = relationship(back_populates="forecasts")


class Donation(Base):
    """Surplus donation entry with safety validation and lifecycle status."""

    __tablename__ = "donations"

    donation_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    donor_id: Mapped[int] = mapped_column(
        ForeignKey("organisations.organisation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), default="Surplus food batch")
    food_category: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    quantity_available: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_surplus: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(20), default="kg")
    quantity_kg: Mapped[float] = mapped_column(Float, nullable=False)
    prepared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    collection_deadline: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    storage_condition: Mapped[str] = mapped_column(
        String(40), default="ambient"
    )  # hot_held | refrigerated | frozen | ambient
    storage_details: Mapped[str] = mapped_column(Text, default="")
    donor_confirmed_safe: Mapped[bool] = mapped_column(Boolean, default=False)
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    safety_review_status: Mapped[str] = mapped_column(
        String(30), default="pending_review"
    )  # eligible | requires_review | ineligible | pending_review
    safety_reasons: Mapped[list] = mapped_column(JSON, default=list)
    donation_status: Mapped[str] = mapped_column(
        String(30), default="available", index=True
    )  # available | pending_acceptance | accepted | scheduled | collected | partially_collected | rejected | expired
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    donor: Mapped[Organisation] = relationship(back_populates="donations")
    matches: Mapped[list["DonationMatch"]] = relationship(
        back_populates="donation", cascade="all, delete-orphan"
    )
    collections: Mapped[list["CollectionRecord"]] = relationship(
        back_populates="donation", cascade="all, delete-orphan"
    )


class RecipientCapability(Base):
    """Recipient storage, category acceptance, capacity, and availability."""

    __tablename__ = "recipient_capabilities"

    capability_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    recipient_id: Mapped[int] = mapped_column(
        ForeignKey("organisations.organisation_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    accepted_food_categories: Mapped[list] = mapped_column(JSON, default=list)
    storage_capabilities: Mapped[list] = mapped_column(
        JSON, default=list
    )  # ambient | refrigerated | frozen | hot_held
    maximum_capacity_kg: Mapped[float] = mapped_column(Float, nullable=False)
    current_committed_kg: Mapped[float] = mapped_column(Float, default=0.0)
    available_collection_windows: Mapped[list] = mapped_column(JSON, default=list)
    is_accepting: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    recipient: Mapped[Organisation] = relationship(back_populates="capabilities")


class DonationMatch(Base):
    """Proposed or optimised match between a donation and a recipient."""

    __tablename__ = "donation_matches"

    match_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    donation_id: Mapped[int] = mapped_column(
        ForeignKey("donations.donation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recipient_id: Mapped[int] = mapped_column(
        ForeignKey("organisations.organisation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    match_score: Mapped[float] = mapped_column(Float, nullable=False)
    proposed_quantity_kg: Mapped[float] = mapped_column(Float, nullable=False)
    allocation_method: Mapped[str] = mapped_column(
        String(40), default="ranked_heuristic"
    )  # ranked_heuristic | nearest_baseline | ortools_optimised
    match_status: Mapped[str] = mapped_column(
        String(30), default="proposed"
    )  # proposed | accepted | rejected | expired
    explanation: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    donation: Mapped[Donation] = relationship(back_populates="matches")
    recipient: Mapped[Organisation] = relationship()


class CollectionRecord(Base):
    """Confirmed collection schedule and verified pickup record."""

    __tablename__ = "collection_records"

    collection_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    donation_id: Mapped[int] = mapped_column(
        ForeignKey("donations.donation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recipient_id: Mapped[int] = mapped_column(
        ForeignKey("organisations.organisation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    collected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    quantity_scheduled_kg: Mapped[float] = mapped_column(Float, nullable=False)
    quantity_collected_kg: Mapped[float] = mapped_column(Float, default=0.0)
    collection_status: Mapped[str] = mapped_column(
        String(30), default="scheduled", index=True
    )  # scheduled | collected | partially_collected | rejected | expired
    confirmation_notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    donation: Mapped[Donation] = relationship(back_populates="collections")
    recipient: Mapped[Organisation] = relationship()
