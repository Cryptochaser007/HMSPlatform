"""Validated requests for the current hospital's inpatient workflows."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from app.models.billing import PaymentMethod
from app.models.ipd import DoseOutcome, DoseType, Payer, PreauthStatus
from app.models.ward import DischargeType

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9_:.-]{0,99}$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2, allow_inf_nan=False)]


class IPDRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)


class Admit(IPDRequest):
    encounter_id: UUID
    bed_id: UUID
    expected_discharge: date | None = None
    package_id: UUID | None = None


class Transfer(IPDRequest):
    bed_id: UUID
    reason: Reason


class BedState(IPDRequest):
    status: Literal["AVAILABLE", "RESERVED", "MAINTENANCE", "CLEANING", "COMPLETE"]


class BedTariff(IPDRequest):
    bed_daily: Money
    nursing_daily: Money


class ChargeTariff(IPDRequest):
    code: Code
    price: Money


class Supply(IPDRequest):
    event_id: UUID
    code: Code
    quantity: int = Field(gt=0, le=1000)


class PackageCreate(IPDRequest):
    name: Label
    price: Money
    inclusion_codes: list[Code] = Field(default_factory=list, max_length=100)


class SplitUpdate(IPDRequest):
    shares: dict[Payer, Annotated[int, Field(ge=0, le=10000)]]

    @model_validator(mode="after")
    def full_allocation(self) -> Self:
        if sum(self.shares.values()) != 10000:
            raise ValueError("Payer shares must add up to 100%")
        return self


class AdvanceMovement(IPDRequest):
    funds_returned: Literal[True] | None = None
    override: Literal[True] | None = None
    justification: str | None = Field(None, min_length=8, max_length=300)
    request_id: UUID
    kind: Literal["APPLY", "REFUND"]
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2, allow_inf_nan=False)
    reason: str | None = Field(None, min_length=3, max_length=200)


class Advance(IPDRequest):
    request_id: UUID
    depositor_name: str | None = Field(None, min_length=2, max_length=60)
    relationship: str | None = Field(None, min_length=2, max_length=40)
    mobile: str | None = Field(None, pattern=r"^[6-9][0-9]{9}$")
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2, allow_inf_nan=False)
    method: Literal["CASH", "CARD", "UPI", "NEFT"]
    depositor: Literal["PATIENT", "RELATIVE", "OTHER"]
    reference: str | None = Field(default=None, pattern=r"^[A-Za-z0-9./_-]{4,64}$")

    @model_validator(mode="after")
    def check_reference(self) -> Self:
        if self.depositor != "PATIENT" and not (self.depositor_name and self.relationship):
            raise ValueError("Enter the depositor name and relationship")
        if self.depositor == "PATIENT" and (self.depositor_name or self.relationship or self.mobile):
            raise ValueError("Use patient details for a self deposit")
        if (self.method == "CASH") == bool(self.reference):
            raise ValueError("Provide a transaction reference only for non-cash advances")
        return self


class PayerPayment(IPDRequest):
    payment_id: UUID
    payer: Payer
    amount: Money = Field(gt=0)
    payment_method: PaymentMethod
    transaction_reference: Label | None = None


class Preauth(IPDRequest):
    insurer_name: Label
    tpa_name: Label | None = None
    policy_number: Label
    approved_amount: Money
    status: PreauthStatus
    preauth_reference_id: Label | None = None

    @model_validator(mode="after")
    def approved_requires_limit(self) -> Self:
        if self.status == PreauthStatus.APPROVED and self.approved_amount == 0:
            raise ValueError("Approved pre-authorizations need a positive limit")
        return self


class DoseSchedule(IPDRequest):
    prescription_item_id: UUID
    administration_type: DoseType
    scheduled_time: AwareDatetime
    iv_rate_ml_hr: Decimal | None = Field(default=None, gt=0, max_digits=8, decimal_places=2)

    @model_validator(mode="after")
    def iv_rate(self) -> Self:
        if (self.administration_type == DoseType.IV_DRIP) != (self.iv_rate_ml_hr is not None):
            raise ValueError("An IV drip requires a rate. Other dose types omit the rate.")
        return self


class DoseRecord(IPDRequest):
    status: DoseOutcome
    remarks: Reason | None = None

    @model_validator(mode="after")
    def require_reason(self) -> Self:
        if self.status != DoseOutcome.GIVEN and not self.remarks:
            raise ValueError("Enter a reason for a missed, held, or refused dose")
        return self


class Surgery(IPDRequest):
    surgeon_id: UUID
    anesthetist_id: UUID
    ot_room: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    procedure_name: Reason
    scheduled_start: AwareDatetime
    anesthesia_notes: Reason | None = None
    surgeon_fee: Money
    ot_charges: Money


class SurgeryState(IPDRequest):
    status: Literal["IN_PROGRESS", "COMPLETED", "CANCELLED"]


class Telemetry(IPDRequest):
    admission_id: UUID
    bed_id: UUID
    device_id: Label | None = Field(default=None, max_length=100)
    recorded_at: AwareDatetime
    heart_rate: int | None = Field(default=None, ge=0, le=350)
    spo2: int | None = Field(default=None, ge=0, le=100)
    bp_systolic: int | None = Field(default=None, ge=0, le=350)
    bp_diastolic: int | None = Field(default=None, ge=0, le=250)
    resp_rate: int | None = Field(default=None, ge=0, le=180)
    temp_celsius: Decimal | None = Field(default=None, ge=15, le=60, decimal_places=2)
    ventilator_mode: Label | None = None
    source: Literal["MONITOR_INGEST", "MANUAL_ENTRY"]

    @model_validator(mode="after")
    def validate_reading(self) -> Self:
        if self.source == "MONITOR_INGEST" and not self.device_id:
            raise ValueError("Monitor readings require a device identifier")
        if not any(
            value is not None
            for value in (
                self.heart_rate,
                self.spo2,
                self.bp_systolic,
                self.bp_diastolic,
                self.resp_rate,
                self.temp_celsius,
                self.ventilator_mode,
            )
        ):
            raise ValueError("At least one reading is required")
        if (
            self.bp_systolic is not None
            and self.bp_diastolic is not None
            and self.bp_diastolic > self.bp_systolic
        ):
            raise ValueError("Diastolic pressure exceeds systolic pressure")
        return self


class DischargeTemplate(IPDRequest):
    specialty: Label
    sections: list[Label] = Field(min_length=1, max_length=20)


class Discharge(IPDRequest):
    template_id: UUID
    discharge_type: DischargeType
    sections: dict[Label, Annotated[str, StringConstraints(max_length=8000)]] = Field(max_length=20)


class AdmissionResult(BaseModel):
    admission_id: UUID
    bill_id: UUID


class MutationResult(BaseModel):
    id: UUID


class DischargeLink(IPDRequest):
    # Legacy input only. Authorization is derived from the verified server-side token.
    link_token: SecretStr | None = Field(default=None, min_length=1, max_length=4096)


class AdmissionIdentity(BaseModel):
    id: UUID
    full_name: str
    registration_number: str
    admission_date: AwareDatetime
