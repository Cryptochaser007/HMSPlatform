"""Validated API input for appointments, OPD timings, and booking administration."""

from datetime import date, time
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from app.models.appointment import VisitType
from app.schemas.patient import PatientCreate

Money = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class SlotSelection(BaseModel):
    slot_start: AwareDatetime


class Cancellation(BaseModel):
    reason: Literal["PATIENT_REQUEST", "DOCTOR_UNAVAILABLE", "DUPLICATE", "SCHEDULING_ERROR", "OTHER"]


class AppointmentBooking(SlotSelection):
    preview_key: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    request_id: UUID
    doctor_id: UUID
    department_id: UUID
    patient_id: UUID | None = None
    patient: PatientCreate | None = None
    pending_id: UUID | None = None
    visit_type: Literal[VisitType.NEW_VISIT, VisitType.FOLLOW_UP] = VisitType.NEW_VISIT
    external_referrer_id: UUID | None = None
    internal_referrer_id: UUID | None = None
    free_visit: bool = False
    health_card: bool = False
    discount_percent: Percent | None = None
    discount_amount: Money | None = None
    remarks: str | None = Field(None, max_length=1000)
    payment_method: Literal["CASH", "UPI", "CARD", "NEFT", "INSURANCE"] | None = None
    tender: Money | None = None

    @model_validator(mode="after")
    def validate_booking(self):
        if sum(value is not None for value in (self.patient_id, self.patient, self.pending_id)) != 1:
            raise ValueError("Select an existing patient, a new patient, or an online request")
        if self.external_referrer_id and self.internal_referrer_id:
            raise ValueError("Select a single referrer")
        if self.discount_percent is not None and self.discount_amount is not None:
            raise ValueError("Enter a discount percentage or a discount amount")
        if (self.payment_method is None) != (self.tender is None):
            raise ValueError("Enter a payment method and tender together")
        if self.tender is not None and self.tender <= 0:
            raise ValueError("Tender must be greater than zero")
        return self


class DepartmentSettings(BaseModel):
    is_active: bool = True
    is_appointment_applicable: bool


class DoctorSettings(BaseModel):
    is_appointment_applicable: bool
    tariff_id: UUID | None = None
    followup_tariff_id: UUID | None = None


class ScheduleInput(BaseModel):
    day_of_week: int = Field(ge=0, le=6)
    start_time: time
    end_time: time
    slot_duration_minutes: int = Field(default=15, ge=5, le=120)
    max_patients_per_slot: int = Field(default=1, ge=1, le=20)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_session(self):
        if any(v.tzinfo or v.second or v.microsecond for v in (self.start_time, self.end_time)):
            raise ValueError("Enter local hospital times to the nearest minute")
        start = self.start_time.hour * 60 + self.start_time.minute
        end = self.end_time.hour * 60 + self.end_time.minute
        if end - start < self.slot_duration_minutes:
            raise ValueError("The schedule must fit at least one slot")
        return self


class LeaveInput(BaseModel):
    starts_at: AwareDatetime
    ends_at: AwareDatetime

    @model_validator(mode="after")
    def validate_range(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("Leave must end after it starts")
        return self


class ExternalReferrerInput(BaseModel):
    name: Name
    contact: str | None = Field(None, max_length=200)


class FollowupSettings(BaseModel):
    appointment_followup_days: int = Field(ge=0, le=90)
    appointment_free_followup: bool


class InvitationInput(BaseModel):
    patient_id: UUID


class OnlineRequest(BaseModel):
    invitation: str = Field(min_length=20, max_length=4096)
    preferred_date: date
    remarks: str | None = Field(None, max_length=1000)
