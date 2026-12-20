"""M1 short-lived evidence. A demographic search or a counter share is never KYC."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select

from app.abdm.client import ABDMError
from app.abdm.config import ABDMMode
from app.core.encryption import decrypt_field, encrypt_field
from app.core.redis_state import InMemoryRedisFallback, get_redis
from app.core.tenant_context import current_hospital
from app.models.patient import Patient

TTL = 300


def number(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{14}|[0-9]{2}(?:-[0-9]{4}){3}", value.strip()):
        raise HTTPException(422, "Invalid ABHA number")
    return value.strip().replace("-", "")


def address(value: object, mode: ABDMMode) -> str:
    suffix = "sbx" if mode == ABDMMode.SANDBOX else "abdm"
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9._-]+@" + suffix, value.strip().lower()):
        raise HTTPException(422, "ABHA address does not match this environment")
    return value.strip().lower()


def positive_kyc(data: dict) -> bool:
    return (data.get("kycVerified") is True
            and data.get("kycStatus", "VERIFIED") == "VERIFIED"
            and data.get("status", "ACTIVE") == "ACTIVE"
            and data.get("abdm_mode") != "MOCK")


def birth_date(data: dict) -> date | None:
    try:
        parts = []
        if data.get("yearOfBirth") and data.get("monthOfBirth") and data.get("dayOfBirth"):
            parts.append(date(int(data["yearOfBirth"]), int(data["monthOfBirth"]), int(data["dayOfBirth"])))
        for key in ("dob", "dateOfBirth"):
            if data.get(key):
                raw = str(data[key]).replace("/", "-")
                if re.fullmatch(r"[0-9]{2}-[0-9]{2}-[0-9]{4}", raw):
                    raw = "-".join(reversed(raw.split("-")))
                parts.append(date.fromisoformat(raw))
        if not parts or len(set(parts)) != 1 or parts[0] > date.today():
            return None
        for field, expected in zip(("yearOfBirth", "monthOfBirth", "dayOfBirth"),
                                   (parts[0].year, parts[0].month, parts[0].day), strict=True):
            if data.get(field) is not None and int(data[field]) != expected:
                return None
        return parts[0]
    except (ValueError, TypeError, OverflowError):
        return None


def demographics_match(record: Any, name: str, gender: str, dob: date | None) -> bool:
    local = " ".join(filter(None, [record.first_name, record.middle_name, record.last_name]))
    sex = getattr(record.gender, "value", record.gender)
    return bool(dob and not record.date_of_birth_estimated and dob == record.date_of_birth
                and {"M": "MALE", "F": "FEMALE", "O": "OTHER", "U": "UNDISCLOSED", "T": "OTHER", "D": "UNDISCLOSED"}.get(gender, gender) == sex
                and local.casefold().split() == name.casefold().split())


async def matched_patient(db, hospital: str, digits: str | None, addr: str, *, adding_number: bool = False) -> Patient | None:
    predicates = [func.lower(func.btrim(Patient.abha_address)) == addr]
    if digits:
        predicates.append(func.replace(func.btrim(Patient.abha_id), "-", "") == digits)
    found = (await db.scalars(select(Patient).where(
        Patient.hospital_id == hospital, or_(*predicates),
    ).limit(2))).all()
    if not found:
        return None
    patient = found[0]
    existing = (patient.abha_id or "").strip().replace("-", "")
    if (len(found) != 1 or patient.is_deleted or not patient.abha_address
            or (digits and existing != digits and (existing or not adding_number))
            or patient.abha_address.strip().lower() != addr):
        raise HTTPException(409, "Conflicting ABHA mapping. Review the existing hospital record.")
    return patient


def _key(user: dict, mode: ABDMMode, purpose: str, handle: str) -> str:
    hospital = current_hospital.get() or {}
    if (mode == ABDMMode.MOCK or not user.get("hospital_id") or not user.get("jti")
            or hospital.get("hospital_id") != user["hospital_id"] or hospital.get("abdm_env") != mode.value):
        raise HTTPException(403, "An authenticated hospital session is required")
    scope = [mode.value, user["hospital_id"], user["user_id"], user["jti"], purpose, handle]
    return "abdm:m1:" + hashlib.sha256(json.dumps(scope).encode()).hexdigest()


async def _state(key: str, save: dict | None = None, *, consume: bool = True) -> dict:
    try:
        redis = await get_redis()
        if isinstance(redis, InMemoryRedisFallback):
            raise HTTPException(503, "Shared verification storage required")
        if save is not None:
            if not await redis.set(key, encrypt_field(json.dumps(save)), ex=TTL, nx=True):
                raise HTTPException(409, "Duplicate verification transaction")
            return {}
        raw = await redis.getdel(key) if consume else await redis.get(key)
        if not raw:
            raise HTTPException(409, "Verification expired or already used. Request a new OTP.")
        return json.loads(decrypt_field(raw))
    except (RedisError, OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(503, "Verification storage unavailable") from exc


async def start(mode: ABDMMode, user: dict, journey: str, patient_id: UUID | None, send) -> dict:
    if mode != ABDMMode.MOCK:
        _key(user, mode, journey, "")
    result = await send()
    if not isinstance(result, dict):
        raise HTTPException(502, "Invalid OTP response")
    txn = result.get("txnId")
    if (not isinstance(txn, str) or not 4 <= len(txn.strip()) <= 120 or result.get("error")
            or (mode != ABDMMode.MOCK and result.get("abdm_mode") == "MOCK")):
        raise HTTPException(502, "OTP transaction unavailable")
    if mode != ABDMMode.MOCK:
        await _state(_key(user, mode, journey, txn), {"patient": str(patient_id) if patient_id else None})
    return {"txnId": txn, "abdm_mode": mode.value, "message": "OTP requested"}


async def require_suggestions(mode: ABDMMode, user: dict, txn: str) -> None:
    if mode != ABDMMode.MOCK:
        await _state(_key(user, mode, "suggestions", txn), consume=False)


async def require_resend(mode: ABDMMode, user: dict, txn: str) -> None:
    if mode != ABDMMode.MOCK:
        await _state(_key(user, mode, "enrol", txn), consume=False)


async def finish(mode: ABDMMode, user: dict, journey: str, txn: str, verify, fetch_profile=None) -> dict:
    mock = mode == ABDMMode.MOCK
    pending: dict = {}
    if mock:
        result = await verify()
    else:
        key = _key(user, mode, journey, txn)
        try:
            redis = await get_redis()
            if isinstance(redis, InMemoryRedisFallback):
                raise HTTPException(503, "Shared verification storage required")
            async with redis.lock(key + ":checking", timeout=90, blocking_timeout=0.1, thread_local=False):
                pending = await _state(key, consume=False)
                try:
                    result = await verify()
                except ABDMError as exc:
                    # Retain the original session and expiry on a correctable OTP rejection.
                    if exc.http_status not in (400, 422):
                        await _state(key)
                    raise
                if isinstance(result, dict) and result.get("authResult") == "failed" and result.get("txnId") == txn:
                    raise HTTPException(422, "OTP verification failed. Check the code or cancel this request.")
                if await _state(key) != pending:
                    raise HTTPException(409, "Verification session changed")
        except (RedisError, OSError) as exc:
            raise HTTPException(503, "Verification unavailable or already in progress") from exc
    if not isinstance(result, dict):
        raise HTTPException(502, "Invalid OTP verification response")
    if not mock and (result.get("txnId") != txn or result.get("error") or result.get("abdm_mode") == "MOCK"
                     or result.get("authResult", "success" if journey == "enrol" else None) != "success"):
        raise HTTPException(403, "Unable to confirm this verification transaction")
    if not mock and journey != "enrol" and "accounts" not in result:
        raise HTTPException(502, "Login did not return account evidence")
    accounts = result.get("accounts", [result.get("ABHAProfile", result)])
    if not isinstance(accounts, list) or not all(isinstance(a, dict) for a in accounts):
        raise HTTPException(502, "Invalid account response")
    if len(accounts) != 1:
        return {"accounts": [{"ending": str(a.get("ABHANumber") or "")[-4:]} for a in accounts],
                "abdm_mode": mode.value, "kycVerified": False, "kycStatus": "UNVERIFIED"}
    profile = accounts[0]
    if not mock and journey == "aadhaar":
        token = result.get("token")
        if (not isinstance(token, str) or not token or any(c.isspace() for c in token)
                or profile.get("status") != "ACTIVE" or not fetch_profile):
            raise HTTPException(403, "An active account and user token are required")
        selected_number = number(profile.get("ABHANumber"))
        selected_address = address(profile.get("preferredAbhaAddress"), mode)
        fetched = await fetch_profile(token)
        if (not isinstance(fetched, dict) or fetched.get("error")
                or number(fetched.get("ABHANumber") or fetched.get("healthIdNumber")) != selected_number
                or address(fetched.get("preferredAbhaAddress") or fetched.get("healthId"), mode) != selected_address
                or any(profile[k] != fetched.get(k) for k in ("name", "gender", "dob", "kycVerified")
                       if k in profile and profile[k] is not None)
                or profile.get("kycStatus", "VERIFIED") != "VERIFIED"
                or profile.get("abdm_mode", mode.value) != mode.value):
            raise HTTPException(409, "Authenticated account and profile disagree")
        profile = fetched
    # Whitelist display fields. Never return an issuer token, OTP or a caller-supplied proof.
    display = {k: profile[k] for k in (
        "name", "gender", "yearOfBirth", "monthOfBirth", "dayOfBirth", "firstName", "lastName",
        "healthId", "healthIdNumber", "ABHANumber", "preferredAbhaAddress", "mobile", "address",
        "districtName", "stateName", "pincode",
    ) if k in profile}
    display.update(abdm_mode=mode.value, kycVerified=False, kycStatus="UNVERIFIED")
    dob = birth_date(profile)
    if dob:
        display.update(yearOfBirth=dob.year, monthOfBirth=dob.month, dayOfBirth=dob.day)
    if not mock and (result.get("abdm_mode", mode.value) != mode.value
                     or profile.get("abdm_mode", mode.value) != mode.value):
        raise HTTPException(403, "Unexpected issuer environment")
    if (not mock and journey == "enrol" and positive_kyc(profile)
            and result.get("kycVerified", True) is True and result.get("kycStatus", "VERIFIED") == "VERIFIED"):
        await _state(_key(user, mode, "suggestions", txn), {"active": True})
    # A mobile account list can require a separate user selection and token exchange.
    if mock or journey != "aadhaar" or not positive_kyc(profile) or not dob or not pending.get("patient"):
        return display
    if (result.get("kycVerified", True) is not True or result.get("kycStatus", "VERIFIED") != "VERIFIED"
            or result.get("status", "ACTIVE") != "ACTIVE" or profile.get("gender") not in ("M", "F", "O")
            or not isinstance(profile.get("name"), str) or not profile["name"].strip()):
        raise HTTPException(409, "Incomplete or conflicting identity")
    numbers = {number(profile[k]) for k in ("healthIdNumber", "ABHANumber") if profile.get(k)}
    addresses = {address(profile[k], mode) for k in ("healthId", "preferredAbhaAddress") if profile.get(k)}
    if len(numbers) != 1 or len(addresses) != 1:
        raise HTTPException(409, "One verified ABHA number and preferred address are required")
    digits, addr = numbers.pop(), addresses.pop()
    if (any(number(result[k]) != digits for k in ("ABHANumber", "healthIdNumber") if result.get(k))
            or any(address(result[k], mode) != addr for k in ("healthId", "preferredAbhaAddress") if result.get(k))
            or (result.get("name") and result["name"] != profile["name"])
            or (result.get("gender") and result["gender"] != profile["gender"])
            or (any(result.get(k) for k in ("dob", "dateOfBirth")) and birth_date(result) != dob)):
        raise HTTPException(409, "Conflicting issuer details")
    proof = secrets.token_urlsafe(32)
    await _state(_key(user, mode, "link", proof), {
        "patient": pending["patient"], "number": digits, "address": addr, "journey": journey,
        "name": profile["name"], "gender": profile["gender"], "birth": dob.isoformat(),
    })
    display.update(verification_id=proof, healthId=addr, healthIdNumber=digits,
                   kycVerified=True, kycStatus="VERIFIED")
    return display


async def consume(mode: ABDMMode, user: dict, proof: str, patient: Patient, digits: str, addr: str) -> None:
    evidence = await _state(_key(user, mode, "link", proof))
    if (evidence["patient"] != str(patient.id) or evidence["number"] != digits or evidence["address"] != addr
            or not demographics_match(patient, evidence["name"], evidence["gender"],
                                      date.fromisoformat(evidence["birth"]))):
        raise HTTPException(409, "Verified identity does not match this patient. Review before linking.")
