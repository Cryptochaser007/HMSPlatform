"""Persisted appointment states and typed data shared across the booking workflow."""

from enum import StrEnum
from typing import TypedDict

from sqlalchemy import Boolean, Column, Date, DateTime, Integer, Numeric, Table, Text, Uuid

from app.core.database import Base

appointments = Table(
    "appointments", Base.metadata,
    Column("id", Uuid, primary_key=True),
    Column("hospital_id", Uuid, nullable=False),
    Column("patient_id", Uuid, nullable=False),
    Column("doctor_id", Uuid),
    Column("department_id", Uuid),
    Column("encounter_id", Uuid),
    Column("bill_id", Uuid),
    Column("referrer_id", Uuid),
    Column("internal_referrer_id", Uuid),
    Column("preferred_date", Date, nullable=False),
    Column("slot_start", DateTime(timezone=True)),
    Column("slot_end", DateTime(timezone=True)),
    Column("seat", Integer),
    Column("status", Text, nullable=False),
    Column("visit_type", Text, nullable=False),
    Column("followup_eligible", Boolean, nullable=False),
    Column("free_visit", Boolean, nullable=False),
    Column("health_card", Boolean, nullable=False),
    Column("cash_change", Numeric(10, 2), nullable=False),
    Column("remarks", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


class AppointmentStatus(StrEnum):
    PENDING = "PENDING"
    BOOKED = "BOOKED"
    CHECKED_IN = "CHECKED_IN"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    NO_SHOW = "NO_SHOW"


class VisitType(StrEnum):
    NEW_VISIT = "NEW_VISIT"
    FOLLOW_UP = "FOLLOW_UP"
    ONLINE_BOOKING = "ONLINE_BOOKING"


class AppointmentActor(TypedDict):
    hospital_id: str
    user_id: str
    role: str
    permissions: list[str]
