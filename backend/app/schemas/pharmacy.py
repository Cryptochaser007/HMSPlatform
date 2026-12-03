"""Pydantic v2 schemas for Pharmacy, Drug Inventory, and Dispensing."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DrugCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    generic_name: str
    brand_name: str | None = None
    drug_type: str
    strength: str
    manufacturer: str | None = None
    hsn_code: str | None = None
    schedule: str | None = None


class DrugUpdate(BaseModel):
    name: str | None = None
    generic_name: str | None = None
    brand_name: str | None = None
    drug_type: str | None = None
    strength: str | None = None
    manufacturer: str | None = None
    is_active: bool | None = None


class DrugResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    generic_name: str
    brand_name: str | None = None
    drug_type: str
    strength: str
    manufacturer: str | None = None
    hsn_code: str | None = None
    schedule: str | None = None
    is_active: bool
    created_at: datetime


class DrugInventoryCreate(BaseModel):
    drug_id: str
    batch_number: str
    expiry_date: date
    quantity_in_stock: int = Field(..., ge=0)
    unit_price: Decimal = Field(..., ge=0)
    mrp: Decimal = Field(..., ge=0)
    gst_percentage: Decimal = Field(default=Decimal("12.00"), ge=0, le=100)
    reorder_level: int = Field(default=10, ge=0)
    location: str | None = None


class DrugInventoryUpdate(BaseModel):
    quantity_in_stock: int | None = None
    unit_price: Decimal | None = None
    mrp: Decimal | None = None
    reorder_level: int | None = None
    location: str | None = None


class QuickStockBatch(DrugInventoryCreate):
    model_config = ConfigDict(str_strip_whitespace=True)
    batch_number: str = Field(min_length=1, max_length=100)
    quantity_in_stock: int = Field(gt=0, le=1_000_000)
    unit_price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    mrp: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    gst_percentage: Decimal = Field(default=Decimal("12.00"), ge=0, le=100, decimal_places=2)
    reorder_level: int = Field(default=10, ge=0, le=1_000_000)
    location: str | None = Field(None, max_length=100)

    @field_validator("drug_id")
    @classmethod
    def valid_drug_id(cls, value: str) -> str:
        return str(UUID(value))


class DrugInventoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    drug_id: str
    batch_number: str
    expiry_date: date
    quantity_in_stock: int
    unit_price: Decimal
    mrp: Decimal
    gst_percentage: Decimal
    reorder_level: int
    location: str | None = None
    created_at: datetime


class DispensingCreate(BaseModel):
    dispensing_id: UUID | None = None
    prescription_item_id: str
    drug_inventory_id: str
    quantity: int = Field(..., ge=1)
    notes: str | None = None


class DispensingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    prescription_item_id: str
    drug_inventory_id: str
    patient_id: str
    dispensed_by: str
    quantity_dispensed: int
    dispensed_at: datetime
    notes: str | None = None


class StockAlertResponse(BaseModel):
    drug_id: str
    drug_name: str
    batch_number: str
    quantity_in_stock: int
    reorder_level: int


class DrugSearchParams(BaseModel):
    name: str | None = None
    generic_name: str | None = None
    drug_type: str | None = None

