"""Pydantic v2 schemas for Clinical Notes, Prescriptions, and Vitals."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.models.radiology import Modality, RadiologyPriority
from app.schemas.encounter import EncounterResponse
from app.schemas.laboratory import LabResultResponse
from app.schemas.radiology import RadiologyReportResponse


class VitalsSchema(BaseModel):
    temperature: float | None = Field(None, ge=30.0, le=45.0, description="°C")
    bp_systolic: int | None = Field(None, ge=50, le=300)
    bp_diastolic: int | None = Field(None, ge=30, le=200)
    pulse: int | None = Field(None, ge=20, le=300, description="bpm")
    spo2: int | None = Field(None, ge=50, le=100, description="%")
    respiratory_rate: int | None = Field(None, ge=5, le=60, description="breaths/min")
    weight: float | None = Field(None, ge=0.5, le=500, description="kg")
    height: float | None = Field(None, ge=20, le=300, description="cm")
    bmi: float | None = None


class ClinicalNoteCreate(BaseModel):
    encounter_id: str
    note_type: str = Field("SOAP", pattern="^(SOAP|PROGRESS|DISCHARGE_SUMMARY|PROCEDURE|NURSING)$")
    subjective: str | None = None
    objective: str | None = None
    assessment: str | None = None
    plan: str | None = None
    vitals: VitalsSchema | None = None
    icd_codes: list[str] | None = None


class ClinicalNoteUpdate(BaseModel):
    subjective: str | None = None
    objective: str | None = None
    assessment: str | None = None
    plan: str | None = None
    vitals: VitalsSchema | None = None
    icd_codes: list[str] | None = None


class ClinicalNoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    encounter_id: str
    author_id: str
    note_type: str
    subjective: str | None = None
    objective: str | None = None
    assessment: str | None = None
    plan: str | None = None
    vitals: dict | None = None
    icd_codes: list[str] | None = None
    is_amendment: bool
    amended_from_id: str | None = None
    created_at: datetime
    finalized_at: datetime | None = None
    digital_signature: str | None = None


class MedicineSelection(BaseModel):
    drug_id: str | None = None
    drug_name: str = Field(min_length=1, max_length=255)
    @field_validator("drug_id")
    @classmethod
    def validate_drug_id(cls, value: str | None) -> str | None:
        return str(UUID(value)) if value else None


MealTiming = Literal["Before Food", "After Food", "With Water"]


class PrescriptionItemCreate(MedicineSelection):
    dosage: str = Field(min_length=1, max_length=100)
    frequency: str = Field(min_length=1, max_length=100)
    route: str = Field(default="Oral", min_length=1, max_length=50)
    duration_days: int = Field(..., ge=1, le=365)
    quantity: int = Field(..., ge=1, le=10000)
    instructions: str | None = Field(None, max_length=1000)
    is_substitutable: bool = True
    meal_timing: list[MealTiming] = Field(default_factory=list, max_length=2)

    @field_validator("drug_name", "dosage", "frequency", "route")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Prescription fields cannot be blank")
        return value

    @field_validator("meal_timing")
    @classmethod
    def validate_timing(cls, value: list[MealTiming]) -> list[MealTiming]:
        chosen = set(value)
        if len(chosen) != len(value) or {"Before Food", "After Food"} <= chosen:
            raise ValueError("Choose only one meal timing")
        return value


class PrescriptionContext(BaseModel):
    diagnosis: str | None = Field(None, max_length=4000)
    icd10_codes: list[str] = Field(default_factory=list, max_length=20)
    vitals: VitalsSchema | None = None
    follow_up_date: date | None = None


class PrescriptionCreate(BaseModel):
    encounter_id: str
    items: list[PrescriptionItemCreate] = Field(..., min_length=1, max_length=50)
    notes: str | None = None
    clinical_context: PrescriptionContext | None = None

    @field_validator("encounter_id")
    @classmethod
    def validate_encounter_id(cls, value: str) -> str:
        return str(UUID(value))


class ReviewSelection(MedicineSelection):
    # Partial regimens are allowed during live review, never at signing.
    dosage: str = ""
    frequency: str = ""
    route: str | None = "Oral"
    duration_days: int | None = None
    quantity: int | None = None
    instructions: str | None = None
    meal_timing: list[MealTiming] = Field(default_factory=list)
    is_substitutable: bool = True


class AllergyCheck(BaseModel):
    encounter_id: UUID
    items: list[ReviewSelection] = Field(min_length=1, max_length=50)


class AllergyWarning(BaseModel):
    drug_id: str | None = None
    drug_name: str
    recorded_allergy: str


class MedicineOverlap(BaseModel):
    first_id: str
    second_id: str
    first_name: str
    second_name: str
    ingredient: str
    strength: str


class AllergyReview(BaseModel):
    overlaps: list[MedicineOverlap] = Field(default_factory=list)
    warnings: list[AllergyWarning] = Field(default_factory=list)
    allergy_review: str | None = None


class PrescriptionSign(BaseModel):
    overlap_reason: str | None = Field(None, max_length=500)
    allergy_review: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")


class PrescriptionItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    drug_id: str | None = None
    drug_name: str
    snomed_ct_code: str | None = None
    dosage: str
    frequency: str
    route: str
    duration_days: int
    quantity: int
    instructions: str | None = None
    is_substitutable: bool
    meal_timing: list[MealTiming] = Field(default_factory=list)


class PrescriptionResponse(AllergyReview):
    model_config = ConfigDict(from_attributes=True)
    id: str
    encounter_id: str
    doctor_id: str
    status: str
    notes: str | None = None
    items: list[PrescriptionItemResponse] = Field(default_factory=list)
    created_at: datetime
    signed_at: datetime | None = None


SOAPText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
ICDCode = Annotated[str, StringConstraints(to_upper=True, strip_whitespace=True, pattern=r"^[A-Z][0-9]{2}(\.[A-Z0-9]{1,4})?$")]


class ConsultationLabOrder(BaseModel):
    test_id: UUID
    priority: Literal["ROUTINE", "URGENT", "STAT"] = "ROUTINE"


class ConsultationRadiologyOrder(BaseModel):
    modality: Modality
    body_part: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    priority: RadiologyPriority = RadiologyPriority.ROUTINE


class ConsultationComplete(BaseModel):
    overlap_reason: str | None = Field(None, max_length=500)
    request_id: UUID
    subjective: SOAPText | None = None
    objective: SOAPText | None = None
    assessment: SOAPText | None = None
    plan: SOAPText | None = None
    icd_codes: list[ICDCode] = Field(default_factory=list, max_length=20)
    vitals: VitalsSchema | None = None
    follow_up_date: date | None = None
    prescription: list[PrescriptionItemCreate] = Field(default_factory=list, max_length=50)
    allergy_review: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    labs: list[ConsultationLabOrder] = Field(default_factory=list, max_length=25)
    radiology: list[ConsultationRadiologyOrder] = Field(default_factory=list, max_length=25)

    @field_validator("subjective", "objective", "assessment", "plan")
    @classmethod
    def blank_to_none(cls, value: str | None) -> str | None:
        return value or None


class ConsultationPatient(BaseModel):
    id: str
    first_name: str
    last_name: str
    registration_number: str
    date_of_birth: date
    gender: str
    blood_group: str | None
    allergies: list[str]
    abha_masked: str | None
    whatsapp_available: bool


class ConsultationContext(EncounterResponse):
    nursing_handover: ClinicalNoteResponse | None = None
    patient: ConsultationPatient
    last_prescription: PrescriptionResponse | None = None
    signed_prescriptions: list[PrescriptionResponse] = Field(default_factory=list)
    latest_note: ClinicalNoteResponse | None = None
    past_visits: list[EncounterResponse]


class ConsultationLabResult(BaseModel):
    id: str
    name: str
    status: str
    tat_breached: bool
    results: list[LabResultResponse]


class ConsultationImagingResult(BaseModel):
    id: str
    modality: str
    body_part: str
    status: str
    report: RadiologyReportResponse | None


class ConsultationHistory(BaseModel):
    notes: list[ClinicalNoteResponse]
    labs: list[ConsultationLabResult]
    radiology: list[ConsultationImagingResult]


class ConsultationResult(BaseModel):
    encounter: EncounterResponse
    note: ClinicalNoteResponse
    prescriptions: list[PrescriptionResponse]
    prescription_pdf_urls: list[str]
    lab_order_ids: list[str]
    radiology_order_ids: list[str]

