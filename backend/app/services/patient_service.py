"""Tenant-bound patient registration, private fields, and blind-index search."""

from datetime import UTC, datetime
from typing import Any
from unicodedata import normalize

from cryptography.exceptions import InvalidTag
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import Text, cast, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.config import get_settings
from app.core.encryption import decrypt_field, hash_field
from app.models.consent import Consent, ConsentStatus, ConsentType
from app.models.patient import Patient
from app.schemas.patient import (
    MEMBERSHIP_DISCOUNTS,
    PRIVACY_NOTICE_VERSION,
    PatientCreate,
    PatientSearchParams,
    PatientUpdate,
    age_at,
    registration_date,
)
from app.utils.helpers import generate_uhid

TENANT = text("public.hms_current_hospital_id()")
NON_STORAGE_FIELDS = {"no_mobile", "staff_discount_code", "approve_staff_discount", "privacy_consent", "aadhaar_number", "share_profile_id", "age", "age_unit"}
SUMMARY_COLUMNS = (
    Patient.id, Patient.registration_number, Patient.first_name, Patient.middle_name,
    Patient.last_name, Patient.date_of_birth, Patient.date_of_birth_estimated, Patient.gender,
    Patient.phone, Patient.email, Patient.city, Patient.state, Patient.blood_group, Patient.allergies,
    Patient.abha_id, Patient.abha_address, Patient.abha_kyc_status, Patient.abha_verified_at,
    Patient.created_at, Patient.membership_discount_percent, Patient.membership_scheme,
    Patient.is_dialysis_patient,
)


def phone_digits(value: str) -> str:
    digits = "".join(c for c in value if "0" <= c <= "9")
    return digits[2:] if len(digits) == 12 and digits.startswith("91") else digits


def name_terms(value: str) -> list[str]:
    cleaned = normalize("NFC", value.casefold())
    return ["".join(c for c in word if c.isalpha())[:40] for word in cleaned.split()[:12]]


def search_hash(hospital: str, family: str, value: str) -> str:
    return hash_field(f"patient:{hospital}:{family}:{value}")


def name_tokens(hospital: str, value: str) -> list[str]:
    return sorted({
        search_hash(hospital, "name", term[:length])
        for term in name_terms(value)
        for length in range(1, len(term) + 1)
    })


async def apply_membership(
    db: AsyncSession, patient: Patient, data: PatientCreate | PatientUpdate, actor: dict,
    *, changed_identity: bool = False,
) -> None:
    scheme = patient.membership_scheme
    if scheme == "Senior Citizen (10%)" and (
        patient.date_of_birth_estimated or age_at(patient.date_of_birth, registration_date(), "YEARS") < 60
    ):
        raise HTTPException(422, "Senior discount requires an exact date of birth and age 60 or older")
    if scheme == "Staff (25%)":
        if (changed_identity or not patient.staff_employee_id or not patient.staff_approved_by
                or data.approve_staff_discount or data.staff_discount_code):
            if actor["role"] != "HOSPITAL_ADMIN":
                raise HTTPException(403, "Hospital administrator approval required for the staff discount")
            if not data.approve_staff_discount or not data.staff_discount_code or not patient.email:
                raise HTTPException(422, "Confirm staff approval and enter staff code and employee email")
            with db.no_autoflush:
                employee = (await db.execute(text("""
                    SELECT u.id, u.full_name FROM public.staff_directory s
                    JOIN public.users u ON (u.hospital_id,u.id)=(s.hospital_id,s.user_id)
                    WHERE s.hospital_id=public.hms_current_hospital_id() AND s.hospital_id=:hospital
                      AND lower(s.staff_code)=lower(:code) AND lower(u.email)=lower(:email)
                      AND u.is_active AND NOT u.is_deleted
                    FOR SHARE OF u,s
                """), {"hospital": patient.hospital_id, "code": data.staff_discount_code,
                       "email": patient.email})).first()
            name = " ".join(filter(None, [patient.first_name, patient.middle_name, patient.last_name]))
            if not employee or employee.full_name.casefold().split() != name.casefold().split():
                raise HTTPException(422, "No matching active employee in this hospital")
            patient.staff_employee_id = str(employee.id)
            patient.staff_approved_by = actor["user_id"]
    else:
        patient.staff_employee_id = patient.staff_approved_by = None
    patient.membership_discount_percent = MEMBERSHIP_DISCOUNTS[scheme]


async def effective_rates(db: AsyncSession, patients: list[Patient]) -> None:
    patients = [p for p in patients if p.membership_scheme in {"Senior Citizen (10%)", "Staff (25%)"}]
    if not patients:
        return
    rates = await db.execute(select(Patient.id, func.hms_membership_rate(text("patients")))
                             .where(Patient.hospital_id == TENANT, Patient.id.in_([p.id for p in patients])))
    by_id = {pid: rate for pid, rate in rates}
    for patient in patients:
        patient.effective_discount = by_id[patient.id]


class PatientService:
    async def register_patient(self, db: AsyncSession, data: PatientCreate, actor: dict) -> Patient:
        hospital = actor["hospital_id"]
        fields = data.model_dump(mode="json", exclude=NON_STORAGE_FIELDS, exclude_none=True)
        fields["date_of_birth"] = data.date_of_birth
        fields["notifications_enabled"] = bool(data.notifications_enabled and data.notification_channels)
        fields["notification_channels"] = list(dict.fromkeys(data.notification_channels or [])) if (
            fields["notifications_enabled"]
        ) else []
        # Retry only a generated UHID collision, preserving the surrounding booking.
        for attempt in range(5):
            patient = Patient(
                **fields, hospital_id=hospital, registration_number=generate_uhid(),
                aadhaar_hash=hash_field(data.aadhaar_number) if data.aadhaar_number else None,
            )
            await apply_membership(db, patient, data, actor)
            self.update_indexes(patient)
            try:
                async with db.begin_nested():
                    db.add(patient)
                    await db.flush()
                break
            except IntegrityError as exc:
                if getattr(exc.orig, "sqlstate", None) != "23505":
                    raise
                constraint = getattr(getattr(exc.orig, "__cause__", None), "constraint_name", None)
                if attempt == 4 or constraint not in {
                    "patients_registration_number_key", "ix_patients_registration_number"
                }:
                    raise HTTPException(409, "A patient identifier is already in use") from None
        await effective_rates(db, [patient])
        return patient

    async def record_privacy_consent(self, db: AsyncSession, patient: Patient, data: PatientCreate) -> None:
        categories = ["registration", "contact"]
        if data.guarantor_info or data.insurance_info or data.pan_number:
            categories.append("billing")
        if data.emergency_contact_name or data.emergency_contact_phone or data.emergency_details:
            categories.append("emergency-contact")
        if data.additional_demographics:
            categories.append("optional-demographics")
        db.add(Consent(
            patient_id=patient.id, hospital_id=patient.hospital_id, consent_type=ConsentType.DATA_PROCESSING,
            purpose="Patient registration and administration of care",
            granted_to=patient.hospital_id, status=ConsentStatus.GRANTED, granted_at=datetime.now(UTC),
            consent_artifact_id=PRIVACY_NOTICE_VERSION, data_categories=categories,
        ))
        await db.flush()

    @staticmethod
    async def flush_identifiers(db: AsyncSession) -> None:
        try:
            await db.flush()
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) == "23505":
                raise HTTPException(409, "A patient identifier is already in use") from None
            raise

    @staticmethod
    def update_indexes(patient: Patient) -> None:
        names = " ".join(filter(None, [patient.first_name, patient.middle_name, patient.last_name]))
        patient.name_search_hash = hash_field(f"{patient.first_name} {patient.last_name}")
        patient.name_search_tokens = name_tokens(patient.hospital_id, names)
        patient.phone_search_hash = (
            search_hash(patient.hospital_id, "phone", phone_digits(patient.phone)) if patient.phone else None
        )

    async def get_patient(
        self, db: AsyncSession, patient_id: str, *, lock: bool = False, summary: bool = False,
    ) -> Patient:
        query = select(Patient).where(Patient.id == patient_id, Patient.hospital_id == TENANT,
                                      Patient.is_deleted.is_(False))
        if lock:
            query = query.with_for_update()
        if summary:
            query = query.options(load_only(*SUMMARY_COLUMNS))
        patient = await db.scalar(query)
        if patient is None:
            raise HTTPException(404, "Patient not found")
        await effective_rates(db, [patient])
        return patient

    async def search_patients(
        self, db: AsyncSession, params: PatientSearchParams, page: int = 1, page_size: int = 20,
    ) -> dict:
        visible = (Patient.hospital_id == TENANT, Patient.is_deleted.is_(False))
        query = select(Patient).where(*visible)
        term = (params.registration_number or params.phone or params.abha_id or params.query or "").strip()
        if params.registration_number:
            query = query.where(func.upper(Patient.registration_number) == term.upper())
        elif params.abha_id or "@" in term or (len(phone_digits(term)) == 14 and bool(term)):
            if not get_settings().ABDM_ENABLED:
                raise HTTPException(403, "ABHA search is unavailable")
            query = query.where(or_(
                func.replace(Patient.abha_id, "-", "") == term.replace("-", ""),
                func.lower(Patient.abha_address) == term.lower(),
            ))
        elif params.phone or (len(phone_digits(term)) == 10 and not any(c.isalpha() for c in term)):
            phone = phone_digits(term)
            if len(phone) != 10:
                raise HTTPException(422, "Enter a 10-digit Indian mobile number")
            hospital = str(await db.scalar(text("SELECT public.hms_current_hospital_id()")))
            # Historical numbers are already encrypted. Read only the number from
            # unindexed rows, with the same tenant predicate as the primary query.
            old = await db.stream(select(Patient.id, cast(Patient.phone, Text)).where(
                *visible, Patient.phone.is_not(None), Patient.phone_search_hash.is_(None)
            ).execution_options(yield_per=200))
            matching: list[str] = []
            async for patient_id, encrypted in old:
                try:
                    if phone_digits(decrypt_field(encrypted)) == phone:
                        matching.append(patient_id)
                except (InvalidTag, InvalidToken, ValueError, TypeError):
                    # An unreadable historical value cannot be indexed or matched.
                    continue
            query = query.where(or_(
                Patient.phone_search_hash == search_hash(hospital, "phone", phone),
                Patient.id.in_(matching),
            ))
        elif term:
            hospital = str(await db.scalar(text("SELECT public.hms_current_hospital_id()")))
            parts = [search_hash(hospital, "name", piece) for piece in name_terms(term) if piece]
            safe = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            matches: list[Any] = [
                Patient.registration_number.ilike(f"%{safe}%", escape="\\"),
                Patient.name_search_hash == hash_field(term),
            ]
            if parts:
                matches.append(Patient.name_search_tokens.contains(parts))
            query = query.where(or_(*matches))
        total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
        items = await db.scalars(query.options(load_only(*SUMMARY_COLUMNS)).order_by(
            Patient.created_at.desc(), Patient.id.desc()
        ).offset((page - 1) * page_size).limit(page_size))
        rows = list(items.all())
        await effective_rates(db, rows)
        return {"items": rows, "total": total, "page": page, "page_size": page_size}

    async def update_patient(self, db: AsyncSession, patient_id: str, data: PatientUpdate, actor: dict) -> Patient:
        patient = await self.get_patient(db, patient_id, lock=True)
        fields = data.model_dump(mode="json", exclude_unset=True, exclude=NON_STORAGE_FIELDS)
        if "date_of_birth_estimated" in fields and "date_of_birth" not in fields:
            raise HTTPException(422, "Enter the date of birth to change its accuracy")
        if "date_of_birth" in fields:
            fields["date_of_birth"] = data.date_of_birth
            fields["date_of_birth_estimated"] = bool(data.date_of_birth_estimated)
        if "is_dialysis_patient" in fields:
            fields["is_dialysis_patient"] = bool(data.is_dialysis_patient)
        if "notifications_enabled" in fields or "notification_channels" in fields:
            channels = list(dict.fromkeys(fields.get("notification_channels") or [])) if (
                "notification_channels" in fields
            ) else patient.notification_channels
            enabled = fields.get("notifications_enabled", patient.notifications_enabled)
            if set(channels or []) & {"SMS", "WHATSAPP"} and not fields.get("phone", patient.phone):
                raise HTTPException(422, "Mobile notifications require a mobile number")
            if enabled and (not channels or ("EMAIL" in channels and not fields.get("email", patient.email))):
                raise HTTPException(422, "Select notification channels with valid contact details")
            fields["notifications_enabled"] = bool(enabled and channels)
            fields["notification_channels"] = channels if fields["notifications_enabled"] else []
        changed = any(k in fields and fields[k] != getattr(patient, k)
                      for k in ("first_name", "middle_name", "last_name", "email", "date_of_birth", "phone"))
        for field, value in fields.items():
            setattr(patient, field, value)
        patient.effective_discount = MEMBERSHIP_DISCOUNTS["General (0%)"]
        await apply_membership(db, patient, data, actor, changed_identity=changed)
        if patient.phone_search_hash is None or fields.keys() & {"first_name", "middle_name", "last_name", "phone"}:
            self.update_indexes(patient)
        patient.updated_at = datetime.now(UTC)
        await self.flush_identifiers(db)
        await effective_rates(db, [patient])
        return patient

    async def soft_delete_patient(self, db: AsyncSession, patient: Patient) -> None:
        patient.is_deleted = True
        patient.first_name = patient.last_name = patient.phone = "REDACTED"
        for field in (
            "email", "abha_id", "abha_address", "aadhaar_hash", "name_search_hash",
            "phone_search_hash", "name_search_tokens", "photo_url", "photo_object_key",
            "landline_number", "pan_number", "previous_last_name", "middle_name", "address_line1",
            "address_line2", "city", "district", "state", "pincode", "guarantor_info",
            "insurance_info", "permanent_address", "emergency_contact_name",
            "emergency_contact_phone", "emergency_details", "employer_info", "occupation",
            "additional_demographics",
        ):
            setattr(patient, field, None)
        patient.notifications_enabled = False
        patient.notification_channels = []
        await db.flush()


patient_service = PatientService()
