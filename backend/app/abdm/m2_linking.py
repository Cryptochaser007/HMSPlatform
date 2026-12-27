"""HIP discovery and patient-initiated links, scoped to the authenticated callback."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import String, and_, cast, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm import m1_identity
from app.abdm.client import ABDMClient, ABDMError
from app.abdm.config import ABDM_ENDPOINTS, ABDMMode
from app.core.config import get_settings
from app.core.encryption import decrypt_field, encrypt_field
from app.core.redis_state import InMemoryRedisFallback, get_redis
from app.core.tenant_context import current_hospital, tenant_cache_key
from app.models.abdm import ABDMCareContextLink as Link
from app.models.clinical import ClinicalNote, Prescription, PrescriptionItem
from app.models.encounter import Encounter
from app.models.patient import Patient

# A delivery adapter must explicitly confirm dispatch to the registered number.
Sender = Callable[[str, str], Awaitable[bool]]
send_otp: Sender | None = None


def scope() -> dict[str, str]:
    hospital = current_hospital.get()
    if not hospital or not hospital.get("hip_id") or hospital["abdm_env"] not in ("SANDBOX", "PRODUCTION"):
        raise ABDMError("Verified hospital required", http_status=403)
    return {"hid": str(hospital["hospital_id"]), "mode": hospital["abdm_env"], "hip": hospital["hip_id"]}


def invalid() -> ABDMError:
    return ABDMError("No eligible patient or care contexts for this request", http_status=409)


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        raise invalid()
    return value


async def verified_patient(db: AsyncSession, pid: str, address: str) -> Patient:
    params = scope()
    try:
        pid = str(UUID(identifier(pid)))
    except ValueError as exc:
        raise invalid() from exc
    patient = await db.scalar(select(Patient).where(
        Patient.id == pid, Patient.hospital_id == params["hid"], Patient.is_deleted.is_(False),
        Patient.abha_address == m1_identity.address(address, ABDMMode(params["mode"])),
        Patient.abha_kyc_status == "VERIFIED", Patient.abha_verified_at.is_not(None),
    ).with_for_update(read=True))
    if not patient or not patient.date_of_birth or patient.date_of_birth_estimated:
        raise invalid()
    if patient.abha_id:
        m1_identity.number(patient.abha_id)
    return patient


def patient_name(patient: Patient) -> str:
    return " ".join(filter(None, [patient.first_name, patient.middle_name, patient.last_name]))


async def contexts(db: AsyncSession, patient: Patient, refs: list[str] | None = None) -> dict[str, dict]:
    hid = patient.hospital_id
    # Do not advertise registrations, empty visits, draft notes or unsigned prescriptions.
    rx = select(Prescription.id).join(PrescriptionItem).where(
        Prescription.encounter_id == Encounter.id, Prescription.hospital_id == hid,
        Prescription.status.in_(["SIGNED", "DISPENSED", "PARTIALLY_DISPENSED"]),
        Prescription.signed_at.is_not(None), Prescription.is_deleted.is_(False),
        PrescriptionItem.hospital_id == hid, PrescriptionItem.is_deleted.is_(False),
    ).exists()
    # Match the exporter's latest finalized note. Optional local documentation
    # must not advertise an empty consultation or fall back to an older note.
    note = select(and_(
        func.length(func.btrim(ClinicalNote.assessment)) > 0,
        func.jsonb_typeof(ClinicalNote.icd_codes) == "array",
        func.jsonb_typeof(ClinicalNote.icd_codes[0]) == "string",
        func.length(func.btrim(ClinicalNote.icd_codes[0].astext)) > 0,
    )).where(
        ClinicalNote.hospital_id == hid, ClinicalNote.encounter_id == Encounter.id,
        ClinicalNote.author_id == Encounter.doctor_id, ClinicalNote.finalized_at.is_not(None),
        ClinicalNote.is_deleted.is_(False), ClinicalNote.note_type == "SOAP",
    ).order_by(ClinicalNote.finalized_at.desc(), ClinicalNote.id).limit(1).scalar_subquery().is_(True)
    pending = select(Link.id).where(
        Link.hospital_id == hid, Link.care_context_ref == cast(Encounter.id, String),
        Link.status.in_(["PENDING", "LINKED"]), Link.is_deleted.is_(False),
    ).exists()
    query = select(Encounter.id, Encounter.created_at, rx.label("has_rx")).where(
        Encounter.patient_id == patient.id, Encounter.hospital_id == hid, Encounter.is_deleted.is_(False),
        Encounter.encounter_type == "OPD", Encounter.status == "COMPLETED", rx | note, ~pending,
    ).order_by(Encounter.created_at.desc(), Encounter.id).limit(20)
    if refs is not None:
        if not 1 <= len(refs) <= 20 or len(set(refs)) != len(refs):
            raise invalid()
        try:
            query = query.where(Encounter.id.in_([str(UUID(ref)) for ref in refs]))
        except ValueError as exc:
            raise invalid() from exc
    result = {str(row.id): {"referenceNumber": str(row.id), "display": f"OPD visit {row.created_at.date()}",
                            "hiType": "Prescription" if row.has_rx else "OPConsultation"}
              for row in await db.execute(query)}
    if refs is not None and result.keys() != set(refs):
        raise invalid()
    return result


def groups(pid: str, visits: dict[str, dict]) -> list[dict]:
    result = []
    for kind in ("Prescription", "OPConsultation"):
        items = [{"referenceNumber": ref, "display": visit["display"]}
                 for ref, visit in visits.items() if visit["hiType"] == kind]
        if items:
            result.append({"referenceNumber": pid, "display": "Hospital patient", "hiType": kind,
                           "careContexts": items, "count": len(items)})
    return result


async def respond(client: ABDMClient, operation: str, body: dict, data: dict) -> dict:
    reply = {**data, "response": {"requestId": identifier(body.get("requestId"))}}
    result = await client._make_request(method="POST", endpoint=ABDM_ENDPOINTS[operation], data=reply,
                                        headers={"X-HIP-ID": scope()["hip"]}, correlation_id=body.get("transactionId"))
    if result.get("error") or result.get("status") in ("FAILED", "FAILURE"):
        raise ABDMError("Gateway refused linking response", http_status=502)
    return reply


async def discover(client: ABDMClient, db: AsyncSession, body: dict) -> dict:
    params = scope()
    txn = identifier(body.get("transactionId"))
    info = body.get("patient")
    if not isinstance(info, dict) or not isinstance(info.get("verifiedIdentifiers"), list):
        raise invalid()
    addr = m1_identity.address(info.get("id"), client.mode)
    candidate = await m1_identity.matched_patient(db, params["hid"], None, addr)
    matched = []
    available: dict[str, dict] = {}
    if candidate and candidate.abha_kyc_status == "VERIFIED" and candidate.abha_verified_at:
        patient = await verified_patient(db, str(candidate.id), addr)
        for item in info["verifiedIdentifiers"]:
            if not isinstance(item, dict) or not isinstance(item.get("value"), str):
                raise invalid()
            kind, value = item.get("type"), item["value"]
            if kind == "MOBILE":
                if not patient.phone or value != patient.phone:
                    raise invalid()
            elif kind in ("ABHA_NUMBER", "HEALTH_ID", "ABHA", "NDHM_HEALTH_NUMBER"):
                if not patient.abha_id or m1_identity.number(value) != m1_identity.number(patient.abha_id):
                    raise invalid()
            elif kind == "ABHA_ADDRESS":
                if value != addr:
                    raise invalid()
            elif kind == "MR":
                if not patient.registration_number or value != patient.registration_number:
                    raise invalid()
            elif kind == "EMAIL":
                if not patient.email or value.casefold() != patient.email.casefold():
                    raise invalid()
            else:
                raise invalid()
            matched.append(kind)
        if (matched and isinstance(info.get("name"), str) and isinstance(info.get("gender"), str)
                and str(info.get("yearOfBirth")) == str(patient.date_of_birth.year)
                and m1_identity.demographics_match(patient, info["name"], info["gender"], patient.date_of_birth)):
            available = await contexts(db, patient)
    if not available or not candidate:
        return await respond(client, "on_discover", body, {"transactionId": txn,
                             "error": {"code": "ABDM-1004", "message": "No eligible records"}})
    evidence = encrypt_field(json.dumps({"address": addr, "visits": available}))
    inserted = await db.scalar(text("""
        INSERT INTO abdm_link_sessions(hospital_id, mode, hip_id, transaction_id, patient_id, evidence, state, expires_at)
        VALUES (:hid,:mode,:hip,:txn,:pid,:evidence,'DISCOVERED',now()+interval '10 minutes')
        ON CONFLICT DO NOTHING RETURNING 1
    """), {**params, "txn": txn, "pid": str(candidate.id), "evidence": evidence})
    if not inserted:
        raise invalid()
    return await respond(client, "on_discover", body, {"transactionId": txn, "matchedBy": matched,
                         "patient": groups(str(candidate.id), available)})


def digest(ref: str, value: str) -> str:
    return hmac.new(get_settings().SECRET_KEY.encode(), f"m2:{ref}:{value}".encode(), hashlib.sha256).hexdigest()


async def challenge(client: ABDMClient, db: AsyncSession, body: dict, *, confirm: bool) -> dict:
    if send_otp is None:
        raise ABDMError("Patient linking requires an authorized delivery provider", http_status=503)
    params = scope()
    confirmation = body.get("confirmation", {})
    if not isinstance(confirmation, dict):
        raise invalid()
    if confirm:
        try:
            ref = str(UUID(identifier(confirmation.get("linkRefNumber"))))
        except (AttributeError, ValueError) as exc:
            raise invalid() from exc
        find = "link_ref=:lookup AND state='CHALLENGED'"
        lookup = ref
    else:
        find = "transaction_id=:lookup AND state='DISCOVERED'"
        lookup = identifier(body.get("transactionId"))
    row = (await db.execute(text("""
        SELECT * FROM abdm_link_sessions WHERE hospital_id=:hid AND mode=:mode AND hip_id=:hip
        AND expires_at > clock_timestamp() AND """ + find + " FOR UPDATE"), {**params, "lookup": lookup})).mappings().first()
    if not row or body.get("transactionId", row["transaction_id"]) != row["transaction_id"]:
        raise invalid()
    snapshot = json.loads(decrypt_field(row["evidence"]))
    pid = str(row["patient_id"])
    patient = await verified_patient(db, pid, snapshot["address"])
    if not patient.phone or body.get("abhaAddress", patient.abha_address) != patient.abha_address:
        raise invalid()
    if not confirm:
        selected = body.get("patient")
        if not isinstance(selected, list) or not selected or body.get("abhaAddress") != patient.abha_address:
            raise invalid()
        refs = []
        for block in selected:
            if (not isinstance(block, dict) or block.get("referenceNumber") != pid
                    or not isinstance(block.get("careContexts"), list) or not block["careContexts"]):
                raise invalid()
            for entry in block["careContexts"]:
                if not isinstance(entry, dict):
                    raise invalid()
                ref = identifier(entry.get("referenceNumber"))
                if ref not in snapshot["visits"] or block.get("hiType") != snapshot["visits"][ref]["hiType"]:
                    raise invalid()
                refs.append(ref)
        visits = await contexts(db, patient, refs)
        if any(snapshot["visits"][key] != value for key, value in visits.items()):
            raise invalid()
        redis = await get_redis()
        if isinstance(redis, InMemoryRedisFallback):
            raise ABDMError("Challenge storage unavailable", http_status=503)
        key = tenant_cache_key(f"abdm:m2:otp:{params['mode']}:{pid}")
        if await redis.eval("""
            local n=redis.call('INCR', KEYS[1])
            if n == 1 then redis.call('EXPIRE', KEYS[1], 900) end
            return n
        """, 1, key) > 3:
            raise ABDMError("Challenge limit reached", http_status=429)
        ref = str(uuid4())
        otp = str(secrets.randbelow(900000) + 100000)
        expiry = datetime.now(UTC) + timedelta(minutes=5)
        snapshot.update(visits=visits, otp=digest(ref, otp), mobile=digest(ref, patient.phone))
        await db.execute(text("""
            UPDATE abdm_link_sessions SET state='CHALLENGED', link_ref=:ref, evidence=:proof, expires_at=:expiry
            WHERE hospital_id=:hid AND mode=:mode AND hip_id=:hip AND transaction_id=:txn
        """), {**params, "txn": lookup, "ref": ref, "proof": encrypt_field(json.dumps(snapshot)), "expiry": expiry})
        if await send_otp(patient.phone, otp) is not True:
            raise ABDMError("OTP delivery unavailable", http_status=503)
        return await respond(client, "on_link_init", body, {"transactionId": lookup, "link": {
            "referenceNumber": ref, "authenticationType": "DIRECT",
            "meta": {"communicationMedium": "MOBILE", "communicationHint": "Registered mobile",
                     "communicationExpiry": expiry.isoformat(timespec="milliseconds").replace("+00:00", "Z")}}})
    token = str(confirmation.get("token"))
    if (not re.fullmatch("[0-9]{6}", token) or not hmac.compare_digest(snapshot["otp"], digest(ref, token))
            or not hmac.compare_digest(snapshot["mobile"], digest(ref, patient.phone))):
        await db.execute(text("""
            UPDATE abdm_link_sessions SET attempts=attempts+1,
              state=CASE WHEN attempts>=4 THEN 'LOCKED' ELSE state END,
              evidence=CASE WHEN attempts>=4 THEN NULL ELSE evidence END WHERE link_ref=:ref
        """), {"ref": ref})
        return await respond(client, "on_link_confirm", body,
                             {"error": {"code": "ABDM-1002", "message": "Challenge rejected"}})
    visits = await contexts(db, patient, list(snapshot["visits"]))
    if visits != snapshot["visits"] or row["expires_at"] <= datetime.now(UTC):
        raise invalid()
    for visit in visits.values():
        db.add(Link(hospital_id=params["hid"], patient_id=pid, patient_reference=pid,
                    abha_address=patient.abha_address, care_context_ref=visit["referenceNumber"],
                    care_context_display=visit["display"], link_ref_number=ref, transaction_id=row["transaction_id"],
                    link_request_hip_id=params["hip"], link_request_mode=params["mode"], auth_mode="MOBILE_OTP",
                    linking_type="USER_INITIATED", status="LINKED", linked_at=datetime.now(UTC)))
    await db.flush()
    await db.execute(text("UPDATE abdm_link_sessions SET state='CONFIRMED',evidence=NULL WHERE link_ref=:ref"),
                     {"ref": ref})
    return await respond(client, "on_link_confirm", body, {"patient": groups(pid, visits)})


async def cached_token(patient: Patient) -> str:
    redis = await get_redis()
    if isinstance(redis, InMemoryRedisFallback):
        raise ABDMError("Shared token storage required", http_status=503)
    key = tenant_cache_key(f"abdm:hip:link-token:{patient.id}")
    value = await redis.get(key)
    record = json.loads(decrypt_field(value)) if value else {}
    expected = {"patient": str(patient.id), "address": patient.abha_address, **scope()}
    if not record.get("token") or any(record.get(k) != v for k, v in expected.items()):
        raise ABDMError("A verified patient link token is required", http_status=409)
    return str(record["token"])
