"""Tenant-scoped appointments, availability, check-in, and consultation billing."""

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction
from app.core.encryption import decrypt_field, encrypt_field
from app.core.rbac import Permission, Role
from app.core.redis_state import get_redis
from app.models.appointment import AppointmentActor, VisitType, appointments
from app.models.billing import Payment, PaymentMethod
from app.models.encounter import Encounter, EncounterStatus, EncounterType
from app.models.patient import Patient
from app.schemas.appointment import AppointmentBooking
from app.schemas.billing import PaymentCreate
from app.schemas.patient import PatientSearchParams
from app.services.billing_service import ZERO, billing_audit, billing_service, enforce_discount
from app.services.encounter_service import OPD_TIMEZONE, encounter_service
from app.services.patient_registration_share import register_with_consent
from app.services.patient_service import patient_service

ACTIVE_SEATS = "('BOOKED','CHECKED_IN','IN_PROGRESS','COMPLETED')"
ELIGIBLE = """
    SELECT u.id, u.full_name AS doctor_name, d.id AS department_id, d.name AS department,
           t.id AS tariff_id,t.service_code,t.service_name,t.unit_price,t.gst_percentage,t.hsn_sac_code,s.followup_tariff_id
    FROM public.users u
    JOIN public.departments d ON d.hospital_id=u.hospital_id AND d.name=u.department
    JOIN public.doctor_service_items s ON (s.hospital_id,s.doctor_id)=(u.hospital_id,u.id)
    JOIN public.service_tariffs t ON (t.hospital_id,t.id)=(s.hospital_id,s.tariff_id)
    WHERE u.hospital_id=:hospital AND u.role='DOCTOR' AND u.is_active AND NOT u.is_deleted
      AND u.is_appointment_applicable AND d.is_active AND NOT d.is_deleted AND d.is_appointment_applicable
      AND d.name NOT IN ('OPD','Outpatient Department (OPD)')
      AND t.is_active AND t.category='OPD_CONSULT'
"""

APPOINTMENT_DETAILS = """
    SELECT a.id,a.patient_id,a.doctor_id,a.department_id,a.encounter_id,a.bill_id,a.preferred_date,
           a.slot_start,a.slot_end,a.status,a.visit_type,a.free_visit,a.followup_eligible,a.health_card,a.cash_change,
           CASE WHEN a.status='PENDING' THEN a.remarks END AS request_note,
           p.registration_number AS uhid,
           u.full_name AS doctor_name,d.name AS department,e.token_number,
           b.total_amount,b.payment_status,
           CASE WHEN b.id IS NULL THEN NULL WHEN b.payment_status='CANCELLED' THEN 0
                ELSE greatest(0,b.total_amount
                  - coalesce((SELECT sum(amount) FROM public.payments
                              WHERE hospital_id=a.hospital_id AND bill_id=b.id AND NOT is_deleted),0)
                  + coalesce((SELECT sum(amount) FROM public.bill_refunds
                              WHERE hospital_id=a.hospital_id AND bill_id=b.id),0))
           END AS balance_due
    FROM public.appointments a
    JOIN public.patients p ON (p.hospital_id,p.id)=(a.hospital_id,a.patient_id) AND NOT p.is_deleted
    LEFT JOIN public.users u ON (u.hospital_id,u.id)=(a.hospital_id,a.doctor_id)
    LEFT JOIN public.departments d ON (d.hospital_id,d.id)=(a.hospital_id,a.department_id)
    LEFT JOIN public.encounters e ON (e.hospital_id,e.id)=(a.hospital_id,a.encounter_id)
    LEFT JOIN public.bills b ON (b.hospital_id,b.id)=(a.hospital_id,a.bill_id)
    WHERE a.hospital_id=:hospital
"""


async def rows(db: AsyncSession, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in (await db.execute(text(sql), params)).mappings()]


async def one(db: AsyncSession, sql: str, **params: Any) -> dict[str, Any] | None:
    result = (await db.execute(text(sql), params)).mappings().first()
    return dict(result) if result else None


async def lock(db: AsyncSession, key: str) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": key})


def today() -> date:
    return datetime.now(OPD_TIMEZONE).date()


def require(actor: AppointmentActor, permission: Permission) -> None:
    if permission.value not in actor["permissions"]:
        raise HTTPException(403, f"Missing permission: {permission.value}")


@asynccontextmanager
async def slot_lock(hospital: str, doctor: str, start: datetime) -> AsyncIterator[None]:
    local = start.astimezone(OPD_TIMEZONE)
    key = f"appt:lock:{hospital}:{doctor}:{local.date()}:{local:%H:%M}"
    token = str(uuid4())
    cache = await get_redis()
    acquired = False
    try:
        try:
            acquired = bool(await cache.set(key, token, nx=True, ex=120))
            if not acquired:
                raise HTTPException(409, "This slot is being booked. Refresh availability and try again")
        except RedisError:
            pass  # PostgreSQL still serializes bookings and enforces the active seat index.
        yield
    finally:
        if acquired:
            try:
                await cache.eval(
                    "if redis.call('get',KEYS[1])==ARGV[1] then return redis.call('del',KEYS[1]) end",
                    1, key, token,
                )
            except (RedisError, AttributeError):
                # The in-process development cache has its own atomic compare-and-delete.
                if hasattr(cache, "compare_and_delete"):
                    await cache.compare_and_delete(key, token)


async def appointment_record(db: AsyncSession, hospital: str, identifier: UUID | str, *, for_update=False) -> dict:
    query = select(appointments).where(
        appointments.c.hospital_id == UUID(hospital), appointments.c.id == UUID(str(identifier)),
    )
    record = (await db.execute(query.with_for_update() if for_update else query)).mappings().first()
    if not record:
        raise HTTPException(404, "Appointment not found")
    return dict(record)


async def present(db: AsyncSession, items: list[dict]) -> list[dict]:
    # Load names through the encrypted patient model, including legacy Fernet values.
    if not items:
        return []
    names = {str(row.id): " ".join(value for value in (row.first_name, row.middle_name, row.last_name) if value)
             for row in (await db.execute(select(Patient.id, Patient.first_name, Patient.middle_name, Patient.last_name)
                         .where(Patient.id.in_([str(item["patient_id"]) for item in items]))))}
    for item in items:
        item["patient_name"] = names.get(str(item["patient_id"]), "")
        item["request_note"] = decrypt_field(item["request_note"]) if item["request_note"] else None
    return items


class AppointmentService:
    async def eligible(self, db: AsyncSession, hospital: str) -> list[dict]:
        return await rows(db, ELIGIBLE + " ORDER BY d.name,u.full_name,u.id", hospital=hospital)

    async def doctor(self, db: AsyncSession, hospital: str, doctor: str) -> dict:
        record = await one(db, ELIGIBLE + " AND u.id=:doctor", hospital=hospital, doctor=doctor)
        if not record:
            raise HTTPException(404, "Doctor is not eligible for appointments")
        return record

    async def slots(self, db: AsyncSession, hospital: str, doctor: str, day: date) -> dict:
        if not today() - timedelta(days=365) <= day <= today() + timedelta(days=365):
            raise HTTPException(422, "Choose a date within one year of today")
        profile = await self.doctor(db, hospital, doctor)
        available = await self.slot_inventory(db, hospital, doctor, day)
        return {"date": day, "doctor_id": doctor, "doctor_name": profile["doctor_name"], "slots": [
            {key: value for key, value in slot.items() if key != "seat"} for slot in available
        ]}

    async def slot_inventory(self, db: AsyncSession, hospital: str, doctor: str, day: date) -> list[dict]:
        floor = datetime.combine(day, time.min, OPD_TIMEZONE)
        sessions = await rows(db, """
            SELECT * FROM public.doctor_schedules WHERE hospital_id=:hospital AND doctor_id=:doctor
              AND day_of_week=:weekday AND is_active ORDER BY start_time
        """, hospital=hospital, doctor=doctor, weekday=day.weekday())
        blocked = await rows(db, """
            SELECT starts_at,ends_at FROM public.doctor_leaves WHERE hospital_id=:hospital
              AND doctor_id=:doctor AND is_active AND starts_at<:end AND ends_at>:start
        """, hospital=hospital, doctor=doctor, start=floor, end=floor + timedelta(days=1))
        reservations = await rows(db, f"""
            SELECT slot_start,slot_end,seat FROM public.appointments WHERE hospital_id=:hospital
              AND doctor_id=:doctor AND status IN {ACTIVE_SEATS} AND preferred_date=:day
            UNION ALL
            SELECT e.appointment_time,e.appointment_time + interval '1 minute',NULL
              FROM public.encounters e WHERE e.hospital_id=:hospital AND e.doctor_id=:doctor AND NOT e.is_deleted
              AND e.appointment_time>=:start AND e.appointment_time<:end AND e.status<>'CANCELLED'
              AND NOT EXISTS (SELECT 1 FROM public.appointments a WHERE a.hospital_id=e.hospital_id AND a.encounter_id=e.id)
        """, hospital=hospital, doctor=doctor, day=day, start=floor, end=floor + timedelta(days=1))
        now = datetime.now(UTC)
        slots = []
        for session in sessions:
            start = datetime.combine(day, session["start_time"], OPD_TIMEZONE)
            finish = datetime.combine(day, session["end_time"], OPD_TIMEZONE)
            duration = timedelta(minutes=session["slot_duration_minutes"])
            while start + duration <= finish:
                end = start + duration
                overlaps = [booking for booking in reservations
                            if booking["slot_start"] < end and booking["slot_end"] > start]
                used = {booking["seat"] for booking in overlaps}
                seats = [i for i in range(1, session["max_patients_per_slot"] + 1) if i not in used]
                if start <= now:
                    status = "PAST"
                elif any(leave["starts_at"] < end and leave["ends_at"] > start for leave in blocked):
                    status = "BLOCKED"
                elif not seats or None in used or any(item["slot_start"] != start for item in overlaps):
                    status = "BOOKED"
                else:
                    status = "AVAILABLE"
                slots.append({
                    "start_time": start, "end_time": end, "status": status,
                    "remaining_capacity": len(seats) if status == "AVAILABLE" else 0,
                    "seat": seats[0] if status == "AVAILABLE" else None,
                })
                start = end
        return slots

    async def available_seat(self, db: AsyncSession, hospital: str, doctor: str, start: datetime) -> dict:
        day = start.astimezone(OPD_TIMEZONE).date()
        if not today() <= day <= today() + timedelta(days=365):
            raise HTTPException(422, "Choose a date within the next year")
        for slot in await self.slot_inventory(db, hospital, doctor, day):
            if slot["start_time"] == start and slot["status"] == "AVAILABLE":
                return slot
        raise HTTPException(409, "This slot is unavailable. Refresh the doctor’s slots")

    async def fetch(self, db: AsyncSession, hospital: str, identifier: UUID | str) -> dict:
        item = await one(db, APPOINTMENT_DETAILS + " AND a.id=:id", hospital=hospital, id=identifier)
        if not item:
            raise HTTPException(404, "Appointment not found")
        return (await present(db, [item]))[0]

    async def list(
        self, db: AsyncSession, hospital: str, day: date | None, department: UUID | None,
        doctor: UUID | None, status: str | None, query: str | None, page: int, visits_only: bool = False,
    ) -> tuple[list[dict], dict[str, int]]:
        sql = APPOINTMENT_DETAILS
        params: dict[str, Any] = {"hospital": hospital, "offset": (page - 1) * 50}
        for column, key, value in (
            ("preferred_date", "day", day), ("department_id", "department", department),
            ("doctor_id", "doctor", doctor),
        ):
            if value is not None:
                sql += f" AND a.{column}=:{key}"
                params[key] = value
        if visits_only:
            sql += " AND a.status IN ('CHECKED_IN','IN_PROGRESS','COMPLETED')"
        if query:
            patients = (await patient_service.search_patients(
                db, PatientSearchParams.model_validate({"query": query}), 1, 100,
            ))["items"]
            if not patients:
                return [], {}
            sql += " AND a.patient_id=ANY(CAST(:patient_ids AS uuid[]))"
            params["patient_ids"] = [UUID(patient.id) for patient in patients]
        # Count the entire filtered day, before status selection and pagination.
        count_sql = "SELECT a.status,count(*) AS n FROM public.appointments a " + sql.split("FROM public.appointments a", 1)[1]
        counts = {r["status"]: r["n"] for r in await rows(db, count_sql + " GROUP BY a.status", **params)}
        if status is not None:
            sql += " AND a.status=:status"
            params["status"] = status
        return await present(db, await rows(
            db, sql + " ORDER BY a.preferred_date DESC,a.slot_start NULLS LAST,a.id LIMIT 51 OFFSET :offset", **params,
        )), counts

    async def followup(
        self, db: AsyncSession, hospital: str, patient: str, profile: dict, day: date,
    ) -> tuple[date | None, bool]:
        if not today() <= day <= today() + timedelta(days=365):
            raise HTTPException(422, "Choose a date within the next year")
        settings = await one(db, """
            SELECT appointment_followup_days,appointment_free_followup FROM public.hospitals WHERE id=:hospital
        """, hospital=hospital)
        if not settings or not settings["appointment_followup_days"]:
            return None, False
        completed = await one(db, """
            SELECT timezone('Asia/Kolkata',coalesce(end_time,check_in_time,created_at))::date AS seen
            FROM public.encounters WHERE hospital_id=:hospital AND patient_id=:patient
              AND (doctor_id=:doctor OR department=:department) AND NOT is_deleted
              AND encounter_type='OPD' AND status='COMPLETED'
              AND timezone('Asia/Kolkata',coalesce(end_time,check_in_time,created_at))::date BETWEEN :lower AND :day
            ORDER BY seen DESC LIMIT 1
        """, hospital=hospital, patient=patient, doctor=profile["id"], department=profile["department"],
            lower=day - timedelta(days=settings["appointment_followup_days"]), day=day)
        expires = completed["seen"] + timedelta(days=settings["appointment_followup_days"]) if completed else None
        return expires, bool(completed and settings["appointment_free_followup"])

    async def quote(self, db: AsyncSession, hospital: str, patient: str, profile: dict,
                    day: date, discount: Decimal) -> tuple[dict, dict]:
        expires, free = await self.followup(db, hospital, patient, profile, day)
        if expires and profile["followup_tariff_id"]:
            fee = await one(db, """
                SELECT service_code,service_name,unit_price,gst_percentage,hsn_sac_code FROM public.service_tariffs
                WHERE hospital_id=:hospital AND id=:id AND is_active AND category='OPD_CONSULT'
            """, hospital=hospital, id=profile["followup_tariff_id"])
            if fee:
                profile = {**profile, **fee}
        tariff = {key: profile[key] for key in ("service_name", "unit_price", "gst_percentage")}
        identity = (hospital, patient, profile["id"], day, expires, free, tariff, discount)
        return profile, {
            "eligible": expires is not None, "free": free, "expires_on": expires, "tariff": tariff,
            "membership_discount_percent": discount,
            "preview_key": hashlib.sha256(repr(identity).encode()).hexdigest(),
        }

    async def guard_duplicate(self, db: AsyncSession, hospital: str, doctor: str, patient: str,
                              start: datetime, identifier: UUID) -> None:
        # The caller holds the hospital/doctor lock even for multi-seat sessions.
        if await one(db, f"""
            SELECT id FROM public.appointments WHERE hospital_id=:hospital AND doctor_id=:doctor
            AND patient_id=:patient AND slot_start=:start AND id<>:id AND status IN {ACTIVE_SEATS}
        """, hospital=hospital, doctor=doctor, patient=patient, start=start, id=identifier):
            raise HTTPException(409, "This patient already has an appointment in this slot.")

    async def verify_referrer(self, db: AsyncSession, actor: AppointmentActor, data: AppointmentBooking) -> None:
        if data.external_referrer_id is not None and not await one(db, """
            SELECT id FROM public.external_referrers WHERE id=:id AND hospital_id=:hospital
        """, id=data.external_referrer_id, hospital=actor["hospital_id"]):
            raise HTTPException(404, "External referrer not found")
        if data.internal_referrer_id is not None and not await one(db, """
            SELECT id FROM public.users WHERE id=:id AND hospital_id=:hospital AND is_active AND NOT is_deleted
        """, id=data.internal_referrer_id, hospital=actor["hospital_id"]):
            raise HTTPException(404, "Referring staff member not found")

    async def book(self, db: AsyncSession, actor: AppointmentActor, data: AppointmentBooking) -> dict:
        hospital, doctor_id = actor["hospital_id"], str(data.doctor_id)
        start = data.slot_start
        day = start.astimezone(OPD_TIMEZONE).date()
        identifier = data.pending_id or data.request_id
        await lock(db, f"appointment-request:{hospital}:{identifier}")
        existing = await one(db, """
            SELECT id,patient_id,doctor_id,department_id,slot_start,status FROM public.appointments
            WHERE id=:id AND hospital_id=:hospital
        """, id=identifier, hospital=hospital)
        if existing and existing["status"] != "PENDING":
            if (existing["doctor_id"], existing["department_id"], existing["slot_start"]) != (
                data.doctor_id, data.department_id, start
            ) or data.patient_id and existing["patient_id"] != data.patient_id:
                raise HTTPException(409, "Appointment request already used")
            return await self.fetch(db, hospital, identifier)
        if data.pending_id and not existing:
            raise HTTPException(404, "Online request not found")
        if existing and not data.pending_id:
            raise HTTPException(409, "Appointment request already used")
        await self.verify_referrer(db, actor, data)
        await lock(db, f"appointment-doctor:{hospital}:{doctor_id}")
        profile = await self.doctor(db, hospital, doctor_id)
        if profile["department_id"] != data.department_id:
            raise HTTPException(422, "The doctor is not in the selected department")

        async with slot_lock(hospital, doctor_id, start):
            slot = await self.available_seat(db, hospital, doctor_id, start)
            if existing:
                current = await appointment_record(db, hospital, identifier, for_update=True)
                if current["status"] != "PENDING":
                    raise HTTPException(409, "Online request is no longer pending")
                patient = await patient_service.get_patient(db, str(current["patient_id"]), summary=True)
            elif data.patient:
                require(actor, Permission.PATIENT_CREATE)
                patient = await register_with_consent(db, data.patient, dict(actor))
            else:
                patient = await patient_service.get_patient(db, str(data.patient_id), summary=True)

            await self.guard_duplicate(db, hospital, doctor_id, patient.id, start, identifier)
            profile, quote = await self.quote(db, hospital, patient.id, profile, day, patient.effective_discount)
            if data.preview_key and data.preview_key != quote["preview_key"]:
                raise HTTPException(409, "Eligibility or fees changed. Review the refreshed quote before booking.")
            eligible, configured_free = quote["eligible"], quote["free"]
            if data.visit_type == VisitType.FOLLOW_UP and not eligible:
                raise HTTPException(422, "No qualifying follow-up visit was found")
            visit = VisitType.ONLINE_BOOKING if existing else (VisitType.FOLLOW_UP if eligible else VisitType.NEW_VISIT)
            free = configured_free or data.free_visit
            if (data.free_visit and not configured_free) or data.discount_percent is not None or data.discount_amount is not None:
                require(actor, Permission.BILLING_UPDATE)
            elevated = actor["role"] in {Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN}
            if data.free_visit and not configured_free:
                enforce_discount(Decimal(100), elevated)
            if data.payment_method is not None:
                if actor["role"] == Role.FRONT_DESK:
                    from app.services.desk_access import access
                    await access(db, actor, "desk_collect")
                    if data.payment_method not in {"CASH", "CARD", "UPI"}:
                        raise HTTPException(422, "Choose Cash, UPI or Card")
                else:
                    require(actor, Permission.PAYMENT_RECEIVE)
            encounter = Encounter(
                hospital_id=hospital, patient_id=patient.id, doctor_id=doctor_id, department=profile["department"],
                encounter_type=EncounterType.OPD, status=EncounterStatus.SCHEDULED, appointment_time=start,
            )
            db.add(encounter)
            await db.flush()
            params = {
                "id": identifier, "hospital": hospital, "patient": patient.id, "doctor": doctor_id,
                "department": data.department_id, "encounter": encounter.id, "day": day, "start": start,
                "end": slot["end_time"], "seat": slot["seat"], "visit": visit.value, "eligible": eligible,
                "free": free, "card": data.health_card, "remarks": encrypt_field(data.remarks) if data.remarks else None,
                "referrer": data.external_referrer_id, "staff_referrer": data.internal_referrer_id,
            }
            if existing:
                await db.execute(text("""
                    UPDATE public.appointments SET doctor_id=:doctor,department_id=:department,encounter_id=:encounter,
                        preferred_date=:day,slot_start=:start,slot_end=:end,seat=:seat,status='BOOKED',visit_type=:visit,
                        followup_eligible=:eligible,free_visit=:free,health_card=:card,remarks=coalesce(:remarks,remarks),
                        referrer_id=:referrer,internal_referrer_id=:staff_referrer,updated_at=now()
                    WHERE hospital_id=:hospital AND id=:id
                """), params)
            else:
                await db.execute(text("""
                    INSERT INTO public.appointments(id,hospital_id,patient_id,doctor_id,department_id,encounter_id,
                        preferred_date,slot_start,slot_end,seat,status,visit_type,followup_eligible,free_visit,
                        health_card,remarks,referrer_id,internal_referrer_id)
                    VALUES (:id,:hospital,:patient,:doctor,:department,:encounter,:day,:start,:end,:seat,'BOOKED',:visit,
                        :eligible,:free,:card,:remarks,:referrer,:staff_referrer)
                """), params)

            price = ZERO if free else profile["unit_price"]
            discount = ZERO
            if not free:
                discount = data.discount_percent if data.discount_percent is not None else patient.effective_discount
                if data.discount_amount is not None:
                    if data.discount_amount > price:
                        raise HTTPException(422, "Discount exceeds the consultation fee")
                    discount = (data.discount_amount * 100 / price).quantize(Decimal("0.000000000001")) if price else ZERO
                if data.discount_percent is not None or data.discount_amount is not None:
                    enforce_discount(discount, elevated)
            bill = await billing_service.capture_opd_consultation(
                db, encounter, profile, price, discount, actor["user_id"],
            )
            if discount or free:
                await billing_audit(db, actor["user_id"], "BillDiscount", bill.id,
                                    {"percent": str(100 if free else discount), "free_visit": free})
            await db.execute(text("UPDATE public.appointments SET bill_id=:bill WHERE hospital_id=:hospital AND id=:id"),
                             {"id": identifier, "hospital": hospital, "bill": bill.id})
            change = ZERO
            if data.tender is not None and data.payment_method is not None:
                if not bill.total_amount or data.payment_method != "CASH" and data.tender > bill.total_amount:
                    raise HTTPException(422, "Tender exceeds the payable amount")
                applied = min(bill.total_amount, data.tender)
                change = data.tender - applied
                await billing_service.record_payment(db, PaymentCreate(
                    bill_id=UUID(bill.id), payment_id=data.request_id, amount=applied,
                    payment_method=PaymentMethod(data.payment_method), transaction_reference=None, notes=None,
                ), actor["user_id"])
                if change:
                    await db.execute(text("""
                        UPDATE public.appointments SET cash_change=:change WHERE hospital_id=:hospital AND id=:id
                    """), {"change": change, "hospital": hospital, "id": identifier})
            await billing_audit(db, actor["user_id"], "Appointment", identifier,
                                {"status": "BOOKED", "encounter_id": encounter.id},
                                AuditAction.UPDATE if existing else AuditAction.CREATE)
            return await self.fetch(db, hospital, identifier)

    async def act(
        self, db: AsyncSession, actor: AppointmentActor, identifier: UUID, action: str, start: datetime | None = None,
        reason: str | None = None,
    ) -> dict:
        hospital = actor["hospital_id"]
        previous = await appointment_record(db, hospital, identifier)
        # Encounter updates acquire the encounter row first and synchronize appointment status with a trigger.
        encounter = await encounter_service.get_encounter(
            db, str(previous["encounter_id"]), lock=True,
        ) if previous["encounter_id"] else None
        record = await appointment_record(db, hospital, identifier, for_update=True)
        status = record["status"]
        if action == "check-in" and status in {"CHECKED_IN", "IN_PROGRESS", "COMPLETED"}:
            return await self.fetch(db, hospital, identifier)
        if action == "cancel" and status == "CANCELLED" or action == "no-show" and status == "NO_SHOW":
            return await self.fetch(db, hospital, identifier)
        if action == "reschedule" and status == "BOOKED" and record["slot_start"] == start:
            return await self.fetch(db, hospital, identifier)
        if status != "BOOKED" and not (status == "PENDING" and action == "cancel"):
            raise HTTPException(409, "This appointment is no longer open for this action")
        if action == "check-in":
            if not encounter or record["preferred_date"] != today():
                raise HTTPException(409, "Check-in is available on the scheduled date")
            await encounter_service.check_in(db, encounter.id)
        elif start is not None and encounter:
            doctor_id = str(record["doctor_id"])
            await lock(db, f"appointment-doctor:{hospital}:{doctor_id}")
            profile = await self.doctor(db, hospital, doctor_id)
            if profile["department_id"] != record["department_id"]:
                raise HTTPException(409, "The doctor’s department changed. Cancel and book a new appointment")
            async with slot_lock(hospital, doctor_id, start):
                slot = await self.available_seat(db, hospital, doctor_id, start)
                day = start.astimezone(OPD_TIMEZONE).date()
                await self.guard_duplicate(db, hospital, doctor_id, str(record["patient_id"]), start, identifier)
                encounter.appointment_time = start
                await db.execute(text("""
                    UPDATE public.appointments SET preferred_date=:day,slot_start=:start,slot_end=:end,
                        seat=:seat,updated_at=now() WHERE id=:id AND hospital_id=:hospital
                """), {"id": identifier, "hospital": hospital, "day": day, "start": start,
                       "end": slot["end_time"], "seat": slot["seat"]})
        else:
            if action == "no-show" and record["slot_end"] > datetime.now(UTC):
                raise HTTPException(409, "Mark a no-show after the appointment ends")
            if record["bill_id"] and not await db.scalar(select(Payment.id).where(
                Payment.hospital_id == hospital, Payment.bill_id == str(record["bill_id"]), Payment.is_deleted.is_(False),
            ).limit(1)):
                await billing_service.cancel_bill(db, str(record["bill_id"]), actor["user_id"])
            await db.execute(text("""
                UPDATE public.appointments SET status=:status,updated_at=now() WHERE id=:id AND hospital_id=:hospital
            """), {"id": identifier, "hospital": hospital, "status": "NO_SHOW" if action == "no-show" else "CANCELLED"})
            if encounter:
                encounter.status = EncounterStatus.CANCELLED
        await db.flush()
        await billing_audit(db, actor["user_id"], "Appointment", identifier, {"action": action, "reason": reason})
        return await self.fetch(db, hospital, identifier)


appointment_service = AppointmentService()
