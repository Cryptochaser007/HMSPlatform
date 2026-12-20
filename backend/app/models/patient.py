"""Patient model with encrypted PII fields and ABDM linkage."""

import enum
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Numeric, String, Text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TenantOwned
from app.core.encryption import EncryptedJSON, EncryptedType


class Gender(str, enum.Enum):
    MALE = "MALE"
    FEMALE = "FEMALE"
    OTHER = "OTHER"
    UNDISCLOSED = "UNDISCLOSED"


class Patient(TenantOwned, Base):
    __tablename__ = "patients"

    # Transient, fail-closed projection. Never persist an eligibility read.
    effective_discount = Decimal(0)

    # ABDM fields
    abha_id: Mapped[Any] = mapped_column(String(50), nullable=True, index=True)
    abha_address: Mapped[Any] = mapped_column(String(255), nullable=True, index=True)
    abha_kyc_status: Mapped[Any] = mapped_column(String(30), nullable=False, default="UNVERIFIED")
    abha_verified_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)

    # PII — encrypted at rest
    first_name: Mapped[Any] = mapped_column(EncryptedType, nullable=False)
    last_name: Mapped[Any] = mapped_column(EncryptedType, nullable=False)
    date_of_birth: Mapped[Any] = mapped_column(Date, nullable=False)
    gender: Mapped[Any] = mapped_column(SAEnum(Gender, name="gender_enum"), nullable=False)
    phone: Mapped[Any] = mapped_column(EncryptedType, nullable=False)
    email: Mapped[Any] = mapped_column(EncryptedType, nullable=True)
    address_line1: Mapped[Any] = mapped_column(EncryptedType, nullable=True)
    address_line2: Mapped[Any] = mapped_column(String(255), nullable=True)
    city: Mapped[Any] = mapped_column(String(100), nullable=True)
    state: Mapped[Any] = mapped_column(String(100), nullable=True)
    pincode: Mapped[Any] = mapped_column(String(10), nullable=True)
    salutation: Mapped[str | None] = mapped_column(String(8))
    middle_name: Mapped[str | None] = mapped_column(EncryptedType)
    landline_number: Mapped[str | None] = mapped_column(EncryptedType)
    secondary_number: Mapped[str | None] = mapped_column(EncryptedType)
    country: Mapped[str] = mapped_column(String(80), server_default="India")
    district: Mapped[str | None] = mapped_column(String(100))
    staff_employee_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    staff_approved_by: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    membership_scheme: Mapped[str] = mapped_column(String(48), server_default="General (0%)")
    membership_discount_percent: Mapped[Any] = mapped_column(Numeric(5, 2), server_default="0")
    marital_status: Mapped[str | None] = mapped_column(String(20))
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    notification_channels: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    employer_info: Mapped[str | None] = mapped_column(EncryptedType)
    previous_last_name: Mapped[str | None] = mapped_column(EncryptedType)
    occupation: Mapped[str | None] = mapped_column(EncryptedType)
    pan_number: Mapped[str | None] = mapped_column(EncryptedType)
    is_dialysis_patient: Mapped[bool] = mapped_column(Boolean, server_default="false")
    date_of_birth_estimated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    permanent_address: Mapped[dict | None] = mapped_column(EncryptedJSON)
    guarantor_info: Mapped[dict | None] = mapped_column(EncryptedJSON)
    insurance_info: Mapped[dict | None] = mapped_column(EncryptedJSON)
    emergency_details: Mapped[dict | None] = mapped_column(EncryptedJSON)
    additional_demographics: Mapped[dict | None] = mapped_column(EncryptedJSON)

    # Aadhaar — never store raw, only HMAC hash
    aadhaar_hash: Mapped[Any] = mapped_column(String(64), nullable=True)

    # Clinical
    blood_group: Mapped[Any] = mapped_column(String(10), nullable=True)
    allergies: Mapped[Any] = mapped_column(JSONB, nullable=True)

    # Emergency contact
    emergency_contact_name: Mapped[Any] = mapped_column(String(255), nullable=True)
    emergency_contact_phone: Mapped[Any] = mapped_column(EncryptedType, nullable=True)

    # Photo
    photo_url: Mapped[Any] = mapped_column(String(500), nullable=True)
    photo_object_key: Mapped[str | None] = mapped_column(Text)

    # Unique Hospital ID — auto-generated
    registration_number: Mapped[Any] = mapped_column(String(50), unique=True, nullable=False, index=True)

    # HMAC hash for searching encrypted name
    name_search_hash: Mapped[Any] = mapped_column(String(64), nullable=True, index=True)
    phone_search_hash: Mapped[str | None] = mapped_column(String(64))
    name_search_tokens: Mapped[list[str] | None] = mapped_column(JSONB)

    # Relationships
    encounters = relationship("Encounter", back_populates="patient", lazy="dynamic")
    consents = relationship("Consent", back_populates="patient", lazy="dynamic")
    bills = relationship("Bill", back_populates="patient", lazy="dynamic")
    admissions = relationship("Admission", back_populates="patient", lazy="dynamic")
    lab_orders = relationship("LabOrder", back_populates="patient", lazy="dynamic")
    radiology_orders = relationship("RadiologyOrder", back_populates="patient", lazy="dynamic")

    def __repr__(self) -> str:
        return f"<Patient UHID={self.registration_number}>"

