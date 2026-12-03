"""Medicine autocomplete and clinician-managed regimen templates."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
ICD10 = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"(?i)^[A-Z][0-9]{2}(?:\.[A-Z0-9]{1,5})?$")]


class MedicineMatch(BaseModel):
    id: UUID
    name: str
    generic_name: str
    brand_name: str | None
    substance_name: str | None
    strength: str
    drug_type: str
    dose_form: str | None
    route_of_administration: str | None
    snomed_ct_code: str | None
    is_hospital_formulary: bool
    stock_status: Literal["IN_STOCK", "LOW_STOCK", "EXTERNAL_RX"]
    available_qty: int
    mrp: Decimal | None
    is_doctor_favorite: bool = False


class MedicineSearchResponse(BaseModel):
    has_inhouse_pharmacy: bool
    items: list[MedicineMatch]


class TemplateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    drug_id: UUID
    default_dosage: ShortText
    default_frequency: ShortText
    default_duration_days: int = Field(ge=1, le=365)
    route: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)] = "Oral"
    instructions: str | None = Field(None, max_length=1000)


class TemplateSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    icd10_code: ICD10
    diagnosis_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=255)]
    items: list[TemplateItem] = Field(min_length=1, max_length=20)


class DiagnosisSuggestion(MedicineMatch):
    template_id: UUID
    icd10_code: str
    diagnosis_name: str
    source: Literal["PERSONAL", "HOSPITAL", "SYSTEM"]
    default_dosage: str
    default_frequency: str
    default_duration_days: int
    route: str
    instructions: str | None
