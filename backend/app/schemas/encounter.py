"""Pydantic v2 schemas for Encounters (OPD/IPD workflow)."""

from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field

from app.core.config import get_settings


class EncounterCreate(BaseModel):
    counter_walk_in: bool = False
    patient_id: str
    doctor_id: UUID
    encounter_type: str = Field(..., pattern="^(OPD|IPD|EMERGENCY)$")
    department: str
    appointment_time: datetime | None = None
    chief_complaint: str | None = None
    priority: str = Field("NORMAL", pattern="^(NORMAL|URGENT|EMERGENCY)$")


class EncounterUpdate(BaseModel):
    status: str | None = None
    notes: str | None = None
    room_number: str | None = None
    follow_up_date: date | None = None
    chief_complaint: str | None = None


class AssignableDoctor(BaseModel):
    department: str | None = None
    id: str
    full_name: str


class TokenResolution(BaseModel):
    patient_id: UUID
    arrival: AwareDatetime
    token_number: int | None
    action: Literal["NO_SHOW", "CANCELLED", "REISSUE"]
    reason: str = Field(min_length=1, max_length=40)


class EncounterResponse(BaseModel):
    patient_name: str | None = None
    uhid: str | None = None
    model_config = ConfigDict(from_attributes=True)
    id: str
    patient_id: str
    doctor_id: str
    doctor_name: str | None = None
    encounter_type: str
    status: str
    token_number: int | None = None
    appointment_time: datetime | None = None
    check_in_time: datetime | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    department: str
    room_number: str | None = None
    chief_complaint: str | None = None
    notes: str | None = None
    follow_up_date: date | None = None
    priority: str
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def opd_wait_minutes(self) -> int | None:
        if self.encounter_type != "OPD" or not self.check_in_time:
            return None
        if not self.start_time and self.status != "CHECKED_IN":
            return None
        end = self.start_time or datetime.now(UTC)
        return max(0, int((end - self.check_in_time).total_seconds() // 60))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def opd_tat_breached(self) -> bool:
        minutes = self.opd_wait_minutes
        return minutes is not None and minutes >= get_settings().OPD_WAIT_TARGET_MINUTES


class QueueResponse(BaseModel):
    token_number: int
    patient_name: str
    patient_id: str
    doctor_name: str
    department: str
    status: str
    check_in_time: datetime | None = None
    estimated_wait_minutes: int | None = None


class AppointmentSlot(BaseModel):
    doctor_id: str
    doctor_name: str
    date: date
    available_slots: list[str]  # ["09:00", "09:30", "10:00", ...]


class EncounterListResponse(BaseModel):
    items: list[EncounterResponse]
    total: int
    page: int
    page_size: int

