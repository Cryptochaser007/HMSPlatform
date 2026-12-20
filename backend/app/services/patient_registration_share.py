"""Short-lived autofill from a patient-initiated Scan & Share event."""

import json
from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm import m1_identity
from app.abdm.availability import require_abdm_enabled
from app.core.audit import AuditAction, get_audit_logger
from app.core.encryption import decrypt_field, encrypt_field
from app.core.redis_state import get_redis
from app.core.tenant_context import current_hospital
from app.models.abdm import ABDMShareProfile
from app.schemas.patient import PRIVACY_NOTICE_VERSION, PatientCreate
from app.services.patient_service import patient_service, phone_digits

ACTIVE = "PENDING_CHECKIN"


async def register_with_consent(db: AsyncSession, data: PatientCreate, user: dict):
    if data.abha_id or data.abha_address or data.share_profile_id:
        require_abdm_enabled()
        if not data.share_profile_id:
            raise HTTPException(409, "Use a fresh Scan & Share or register without ABHA and verify separately")
        if "ABDM_LINK" not in user.get("permissions", []):
            raise HTTPException(403, "ABHA linking permission required")
    source = None
    if data.share_profile_id:
        source = await find_profile(db, user["hospital_id"], data.share_profile_id, lock=True)
        if not matches_registration(source, data):
            raise HTTPException(409, "Scan the patient’s ABHA again or review the shared identifiers")
        dob = (await read_autofill(source, user["hospital_id"]))["fields"].get("date_of_birth")
        if (not dob or not m1_identity.demographics_match(data, source.patient_name, source.gender,
                                                         date.fromisoformat(dob))):
            raise HTTPException(409, "Shared name, date of birth and gender must match. Rescan or register without ABHA.")
        if await m1_identity.matched_patient(db, user["hospital_id"], data.abha_id, data.abha_address or ""):
            raise HTTPException(409, "ABHA already registered. Search for the existing hospital patient.")
    patient = await patient_service.register_patient(db, data, user)
    await patient_service.record_privacy_consent(db, patient, data)
    if source:
        source.patient_id = patient.id
        source.status = "REGISTERED"
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.CREATE, entity_type="Patient", entity_id=patient.id,
        new_value={"uhid": patient.registration_number, "staff_discount_approved": bool(patient.staff_approved_by), "privacy_notice_version": PRIVACY_NOTICE_VERSION},
    )
    return patient


def redis_key(hospital: str, profile_id: str) -> str:
    return f"patient-registration-share:{hospital}:{profile_id}"


def active_profiles(hospital: str):
    context = current_hospital.get() or {}
    return select(ABDMShareProfile).where(
        ABDMShareProfile.source_mode.in_(["SANDBOX", "PRODUCTION"]),
        ABDMShareProfile.source_mode == context.get("abdm_env"),
        ABDMShareProfile.hip_id == context.get("hip_id"),
        ABDMShareProfile.hospital_id == hospital,
        ABDMShareProfile.status == ACTIVE,
        ABDMShareProfile.patient_id.is_(None),
        ABDMShareProfile.is_deleted.is_(False),
        ABDMShareProfile.expires_at > func.now(),
    )


async def recent_profiles(db: AsyncSession, hospital: str) -> list[dict]:
    profiles = await db.scalars(active_profiles(hospital).order_by(
        ABDMShareProfile.created_at.desc()
    ).limit(25))
    return [{"id": p.id, "token_number": p.token_number, "patient_name": p.patient_name} for p in profiles]


async def find_profile(
    db: AsyncSession, hospital: str, share_id: UUID | None, abha_address: str | None = None,
    *, lock: bool = False,
) -> ABDMShareProfile:
    query = active_profiles(hospital)
    if share_id:
        query = query.where(ABDMShareProfile.id == str(share_id))
    elif abha_address:
        query = query.where(func.lower(ABDMShareProfile.abha_address) == abha_address.lower())
    else:
        raise HTTPException(404, "An active Scan & Share profile is required")
    query = query.order_by(ABDMShareProfile.created_at.desc()).limit(1)
    result = await db.scalar(query.with_for_update() if lock else query)
    if not result:
        raise HTTPException(404, "Ask the patient to share their profile at this hospital")
    return result


def matches_registration(profile: ABDMShareProfile, data: PatientCreate) -> bool:
    return bool(
        data.abha_address and data.abha_address == profile.abha_address.lower()
        and data.abha_id == (profile.abha_number.replace("-", "") if profile.abha_number else None)
    )


def shared_demographics(data: dict, mobile) -> dict[str, str]:
    details: dict[str, str] = {}
    for field, camel in (("first_name", "firstName"), ("middle_name", "middleName"), ("last_name", "lastName")):
        if data.get(camel):
            details[field] = str(data[camel])[:255]
    number = phone_digits(str(mobile)) if mobile else ""
    if len(number) == 10 and number[0] in "6789":
        details["phone"] = number
    try:
        if data.get("dateOfBirth"):
            birth = date.fromisoformat(str(data["dateOfBirth"]))
        else:
            birth = date(int(data["yearOfBirth"]), int(data["monthOfBirth"]), int(data["dayOfBirth"]))
        details["date_of_birth"] = birth.isoformat()
    except (KeyError, TypeError, ValueError):
        pass
    raw_address = data.get("address")
    address = raw_address if isinstance(raw_address, dict) else data
    if isinstance(raw_address, str) and raw_address.strip():
        details["address_line1"] = raw_address[:255]
    for field, camel, limit in (
        ("address_line1", "line", 255), ("district", "district", 100), ("state", "state", 100),
        ("city", "city", 100), ("pincode", "pincode", 6),
    ):
        value = address.get(camel)
        if isinstance(value, (str, int)) and str(value).strip():
            details[field] = str(value)[:limit]
    return details


async def remember_demographics(hospital: str, profile_id: str, data: dict, mobile) -> None:
    private = shared_demographics(data, mobile)
    if private:
        await (await get_redis()).set(redis_key(hospital, profile_id), encrypt_field(json.dumps(private)), ex=1800)


async def read_autofill(profile: ABDMShareProfile, hospital: str) -> dict:
    words = str(profile.patient_name).split(maxsplit=1)
    gender = str(profile.gender).upper()
    details = {
        "first_name": words[0] if words else "",
        "last_name": words[1] if len(words) > 1 else "",
        "gender": {"M": "MALE", "F": "FEMALE", "O": "OTHER", "U": "UNDISCLOSED", "T": "OTHER", "D": "UNDISCLOSED"}.get(gender, gender),
        "abha_id": profile.abha_number.replace("-", "") if profile.abha_number else None,
        "abha_address": profile.abha_address.lower(),
    }
    if details["gender"] not in {"MALE", "FEMALE", "OTHER", "UNDISCLOSED"}:
        details["gender"] = None
    if profile.expires_at > datetime.now(UTC):
        token = await (await get_redis()).get(redis_key(hospital, profile.id))
        if token:
            details.update(json.loads(decrypt_field(token)))
    return {"share_profile_id": profile.id, "fields": details}
