"""Request and response contracts for the billing ledger."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.billing import BillItemType, BillType, PaymentMethod
from app.models.ipd import Payer

Money = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
PositiveMoney = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
Percentage = Annotated[Decimal, Field(ge=0, le=100, decimal_places=2)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class TariffCategory(StrEnum):
    OPD_CONSULT = "OPD_CONSULT"
    IPD_BED = "IPD_BED"
    LAB = "LAB"
    RADIOLOGY = "RADIOLOGY"
    PROCEDURE = "PROCEDURE"
    NURSING = "NURSING"
    CONSUMABLE = "CONSUMABLE"


class TariffInput(BaseModel):
    service_code: Code
    service_name: Description = Field(max_length=200)
    category: TariffCategory
    unit_price: Money
    gst_percentage: Percentage = Decimal(0)
    hsn_sac_code: str | None = Field(None, max_length=20, pattern=r"^[0-9]+$")
    is_active: bool = True


class TariffResponse(TariffInput):
    id: UUID


class ConsultationRateInput(BaseModel):
    doctor_id: UUID | None = None
    unit_price: Money
    gst_percentage: Percentage
    hsn_sac_code: str | None = Field(None, max_length=20, pattern=r"^[0-9]+$")
    is_active: bool = True


class ConsultationRateResponse(BaseModel):
    configured: TariffResponse | None
    effective: TariffResponse | None
    effective_scope: Literal["DOCTOR", "DEPARTMENT", "HOSPITAL"] | None


class BillItemCreate(BaseModel):
    item_type: BillItemType
    description: Description
    quantity: int = Field(1, ge=1, le=100000)
    unit_price: Money = Decimal(0)
    discount_percent: Percentage = Decimal(0)
    tax_percent: Percentage = Decimal(0)
    reference_id: UUID | None = None
    hsn_sac_code: str | None = Field(None, max_length=20, pattern=r"^[0-9]+$")
    department: BillType | None = None
    catalog_type: Literal["TARIFF", "LAB_TEST", "DRUG_BATCH"] | None = None
    catalog_id: UUID | None = None

    @model_validator(mode="after")
    def require_price_source(self) -> "BillItemCreate":
        if (self.catalog_type is None) != (self.catalog_id is None):
            raise ValueError("Catalog type and ID must be provided together")
        if self.catalog_id is None and (
            self.item_type != BillItemType.OTHER or "unit_price" not in self.model_fields_set
        ):
            raise ValueError("Select a catalog entry or enter a price for an ad-hoc charge")
        return self


class UPISettings(BaseModel):
    upi_vpa: str | None = Field(None, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.-]*$")


class BillCreate(BaseModel):
    patient_id: UUID
    encounter_id: UUID | None = None
    bill_type: BillType
    items: list[BillItemCreate] = Field(min_length=1, max_length=200)
    notes: str | None = Field(None, max_length=1000)
    discount_amount: Money = Decimal(0)
    reference_id: UUID | None = None


class BillItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    item_type: str
    description: str
    quantity: int
    unit_price: Decimal
    discount_percent: Decimal
    tax_percent: Decimal
    total: Decimal
    reference_id: str | None = None
    rcm_department: str | None = None
    hsn_sac_code: str | None = None
    tax_inclusive: bool = False
    is_package_included: bool = False
    ipd_unpriced: bool = False


class BillResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    bill_number: str
    encounter_id: str | None = None
    patient_id: str
    bill_type: str
    subtotal: Decimal
    discount_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    payment_status: str
    notes: str | None = None
    items: list[BillItemResponse] = Field(default_factory=list)
    created_at: datetime
    card_ready: bool = False
    visit_at: datetime | None = None
    visit_doctor: str | None = None
    visit_department: str | None = None
    patient_name: str | None = None
    uhid: str | None = None
    paid_amount: Decimal = Decimal(0)
    balance_due: Decimal = Decimal(0)
    has_unpriced_items: bool = False


class PaymentInput(BaseModel):
    amount: PositiveMoney
    payment_method: PaymentMethod
    transaction_reference: str | None = Field(None, max_length=96)
    notes: str | None = Field(None, max_length=1000)
    payment_id: UUID | None = None
    payer: Payer = Payer.SELF_PAY


class PaymentCreate(PaymentInput):
    bill_id: UUID


class PaymentResponse(BaseModel):
    id: UUID
    bill_id: UUID
    amount: Decimal
    payment_method: PaymentMethod
    transaction_reference: str | None = None
    payment_date: datetime
    receipt_number: str
    notes: str | None = None
    payer: Payer | None = None


class RefundInput(BaseModel):
    payment_id: UUID
    amount: PositiveMoney
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    refund_method: PaymentMethod
    issue_credit: bool = True
    refund_id: UUID | None = None


class RefundResponse(BaseModel):
    id: UUID
    payment_id: UUID
    amount: Decimal
    credit_amount: Decimal
    refund_method: PaymentMethod
    refunded_at: datetime
    credit_note_number: str


class BillDiscount(BaseModel):
    amount: Money


class ChargePricing(BaseModel):
    unit_price: Money
    gst_percentage: Percentage
    hsn_sac_code: str | None = Field(None, max_length=20, pattern=r"^[0-9]+$")


class BillSummary(BaseModel):
    total_bills: int
    total_amount: Decimal
    total_collected: Decimal
    total_pending: Decimal
    total_cancelled: Decimal
    period: str
    active_ipd_bills: int = 0
    insurance_pending: Decimal = Decimal(0)
