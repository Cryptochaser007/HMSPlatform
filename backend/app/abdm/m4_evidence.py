"""Bind independent registry readbacks to the tenant, facility, bridge and clinical account."""
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm.hfr_service import hfr_service
from app.abdm.hpr_service import hpr_service
from app.abdm.m4_registry import Binding, Code, Evidence, Name, binding, one
from app.core.audit import AuditAction, AuditLogger
from app.models.registry import HFRFacility, HPRPractitioner
from app.models.user import User

Service = Literal["HIP", "HIU"]
MAX_AGE = timedelta(hours=24)


class Link(Evidence):
    facilityId: Code
    bridgeId: Code
    serviceId: Code
    hipName: Name
    type: Service
    active: bool


def provenance(b: Binding) -> dict:
    return {"version": "M4-1", "mode": b.mode, "bridge": b.bridge, "facility": b.facility}


def fresh(row: HPRPractitioner | HFRFacility, b: Binding) -> bool:
    now = datetime.now(UTC)
    return bool(row.synced_at and now - MAX_AGE < row.synced_at <= now and row.bridge_code == b.bridge
                and isinstance(row.source_payload, dict) and row.source_payload.get("evidence") == provenance(b))


async def _audit(db: AsyncSession, entity: str, actor: str, subject: str, state: str) -> None:
    await AuditLogger().log(db, user_id=actor, action=AuditAction.UPDATE, entity_type=entity,
                            entity_id=subject, new_value={"state": state})


async def flush(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "Registry identity conflict") from None


async def sync_facility(db: AsyncSession, facility: str, actor: str) -> dict:
    b = binding()
    if facility != b.facility:
        raise HTTPException(403, "Facility is outside this hospital")
    row = await db.scalar(select(HFRFacility).where(
        HFRFacility.hospital_id == b.hospital, HFRFacility.hfr_id == facility,
        HFRFacility.is_deleted.is_(False)).with_for_update())
    try:
        profile = await hfr_service.get_facility_profile(facility)
    except HTTPException:
        if row and row.registry_status == "ACTIVE" and fresh(row, b):
            row.registry_status = "UNCONFIRMED"
            await _audit(db, "M4_FACILITY", actor, row.id, row.registry_status)
            # A failed recheck must invalidate trust even though the route returns an error.
            await db.commit()
        raise
    if row is None:
        if not profile.is_active:
            raise HTTPException(409, "Facility is not verified and active")
        row = HFRFacility(hospital_id=b.hospital, hfr_id=facility, facility_name=profile.name)
        db.add(row)
    if profile.is_active:
        row.facility_name, row.facility_type = profile.name, profile.facility_type
        row.address = {"address": profile.address, "ownership": profile.ownership,
                       "specialities": profile.specialities, "services": profile.services}
    row.registry_status = "ACTIVE" if profile.is_active else "UNVERIFIED"
    row.synced_at, row.bridge_code = datetime.now(UTC), b.bridge
    row.source_payload = {"evidence": provenance(b), "status": profile.status}
    await flush(db)
    await _audit(db, "M4_FACILITY", actor, row.id, row.registry_status)
    return {"id": row.id, "hfr_id": row.hfr_id, "facility_name": row.facility_name,
            "registry_status": row.registry_status, "synced_at": row.synced_at}


async def doctor(db: AsyncSession, b: Binding, registration: str) -> User:
    users = (await db.scalars(select(User).where(
        User.hospital_id == b.hospital, User.role == "DOCTOR", User.is_active.is_(True),
        User.is_deleted.is_(False), User.registration_number == registration).limit(2))).all()
    if len(users) != 1:
        raise HTTPException(409, "One active hospital doctor with this registration is required")
    return users[0]


async def sync_doctor(db: AsyncSession, registration: str, council: str, actor: str, *, save: bool = True) -> dict:
    b = binding()
    user = await doctor(db, b, registration)
    previous = await professional(db, b, str(user.id)) if save else None
    try:
        profile = await hpr_service.verify_doctor(registration, council)
        if (profile.name.casefold().split() != user.full_name.casefold().split()
                or (previous and previous.hpr_id != profile.hpr_id)):
            raise HTTPException(409, "Professional identity mismatch")
    except HTTPException:
        if previous and previous.source_payload.get("council") == council:
            previous.registry_status = "UNCONFIRMED"
            await _audit(db, "M4_PROFESSIONAL", actor, previous.id, previous.registry_status)
            await db.commit()
        raise
    if not save:
        return profile.model_dump() | {"is_verified": profile.is_verified}
    rows = (await db.scalars(select(HPRPractitioner).where(
        HPRPractitioner.hospital_id == b.hospital, HPRPractitioner.is_deleted.is_(False),
        ((HPRPractitioner.hpr_id == profile.hpr_id) | (HPRPractitioner.user_id == user.id))
    ).limit(2).with_for_update().execution_options(populate_existing=True))).all()
    if len(rows) > 1:
        raise HTTPException(409, "Conflicting professional identities")
    if rows:
        row = rows[0]
        if (row.hpr_id != profile.hpr_id or row.user_id not in (None, user.id)
                or row.registration_number != registration
                or not isinstance(row.source_payload, dict) or row.source_payload.get("council", council) != council):
            raise HTTPException(409, "Professional already bound to another identity")
    else:
        if not profile.is_verified:
            raise HTTPException(409, "Professional is not verified")
        row = HPRPractitioner(hospital_id=b.hospital, hpr_id=profile.hpr_id, registration_number=registration)
        db.add(row)
    if profile.is_verified:
        row.user_id, row.practitioner_name = user.id, profile.name
        row.specialties = [profile.speciality] if profile.speciality else []
    row.registry_status = "VERIFIED" if profile.is_verified else "UNVERIFIED"
    row.synced_at, row.bridge_code = datetime.now(UTC), b.bridge
    row.source_payload = {"evidence": provenance(b), "council": council, "status": profile.status}
    await flush(db)
    await _audit(db, "M4_PROFESSIONAL", actor, row.id, row.registry_status)
    return {"id": row.id, "hpr_id": row.hpr_id, "practitioner_name": row.practitioner_name,
            "registry_status": row.registry_status}


async def facility_record(db: AsyncSession, b: Binding) -> HFRFacility:
    row = await db.scalar(select(HFRFacility).where(
        HFRFacility.hospital_id == b.hospital, HFRFacility.hfr_id == b.facility,
        HFRFacility.registry_status == "ACTIVE", HFRFacility.is_deleted.is_(False)))
    if not row or not fresh(row, b):
        raise HTTPException(403, "Current facility verification required")
    return row


async def professional(db: AsyncSession, b: Binding, uid: str) -> HPRPractitioner | None:
    rows = (await db.execute(select(HPRPractitioner, User).join(User, User.id == HPRPractitioner.user_id).where(
        HPRPractitioner.hospital_id == b.hospital, HPRPractitioner.user_id == uid,
        HPRPractitioner.registry_status == "VERIFIED", HPRPractitioner.is_deleted.is_(False),
        User.hospital_id == b.hospital, User.role == "DOCTOR", User.is_active.is_(True),
        User.is_deleted.is_(False), User.registration_number == HPRPractitioner.registration_number,
    ).limit(2))).all()
    if len(rows) == 1:
        row, user = rows[0]
        if (fresh(row, b) and row.source_payload.get("council") and row.hpr_id
                and row.practitioner_name.casefold().split() == user.full_name.casefold().split()):
            return row
    return None


async def reconcile_link(db: AsyncSession, kind: Service, actor: str, desired: bool | None) -> dict:
    b = binding()
    facility = await facility_record(db, b)
    sid = b.hip if kind == "HIP" else b.hiu
    if not sid:
        raise HTTPException(403, "Service not assigned")
    params = {"hid": UUID(b.hospital), "mode": b.mode, "kind": kind, "service": sid,
              "bridge": b.bridge, "facility": b.facility}
    # Serialize updates per facility. A lost response must leave exchange closed.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:facility, 0))"), params)
    await db.execute(text("""UPDATE abdm_registry_links SET active=false
        WHERE hospital_id=:hid AND mode=:mode AND service_type=:kind"""), params)
    try:
        if desired is not None:
            await b.call("bridge.update", facilityId=b.facility, facilityName=facility.facility_name,
                         HRP=[{"bridgeId": b.bridge, "hipName": facility.facility_name, "type": kind, "active": desired}])
        result = await b.call("bridge.read", serviceId=sid, type=kind)
        link = one(Link, result)
        if (link.facilityId != b.facility or link.bridgeId != b.bridge or link.type != kind
                or link.serviceId != sid or link.hipName != facility.facility_name
                or (desired is not None and link.active != desired)):
            raise HTTPException(409, "Bridge readback mismatch")
    except HTTPException:
        await _audit(db, "M4_BRIDGE_" + kind, actor, facility.id, "UNCONFIRMED")
        await db.commit()
        raise
    try:
        await db.execute(text("""
            INSERT INTO abdm_registry_links(hospital_id,mode,facility_id,bridge_id,service_type,service_id,active,checked_at)
            VALUES(:hid,:mode,:facility,:bridge,:kind,:service,:active,now())
            ON CONFLICT(hospital_id,mode,service_type) DO UPDATE SET
            facility_id=excluded.facility_id,bridge_id=excluded.bridge_id,service_id=excluded.service_id,
            active=excluded.active,checked_at=now()
        """), params | {"active": link.active})
    except IntegrityError:
        raise HTTPException(409, "Service ownership conflict") from None
    await _audit(db, "M4_BRIDGE_" + kind, actor, facility.id, "ACTIVE" if link.active else "INACTIVE")
    return {"service_type": kind, "active": link.active}


async def require_exchange(db: AsyncSession, kind: Service, doctors: set[str]) -> None:
    b = binding()
    await facility_record(db, b)
    active = await db.scalar(text("""
        SELECT active FROM abdm_registry_links WHERE hospital_id=:hid AND mode=:mode AND facility_id=:facility
        AND bridge_id=:bridge AND service_type=:kind AND service_id=:service
        AND checked_at > :cutoff AND checked_at <= clock_timestamp()
    """), {"hid": UUID(b.hospital), "mode": b.mode, "bridge": b.bridge, "kind": kind,
           "facility": b.facility, "service": b.hip if kind == "HIP" else b.hiu,
           "cutoff": datetime.now(UTC) - MAX_AGE})
    if not active or not doctors:
        raise HTTPException(403, "Current facility bridge verification required")
    for uid in doctors:
        if not await professional(db, b, uid):
            raise HTTPException(403, "Current practitioner verification required")
