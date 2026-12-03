"""Appointment eligibility and schedule administration."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction
from app.models.appointment import AppointmentActor
from app.schemas.appointment import (
    DepartmentSettings,
    DoctorSettings,
    FollowupSettings,
    LeaveInput,
    ScheduleInput,
)
from app.services.appointment_service import lock, one, rows
from app.services.billing_service import billing_audit


async def settings(db: AsyncSession, hospital: str) -> dict:
    return {
        "departments": await rows(db, """
            SELECT id,name,is_active,is_appointment_applicable FROM public.departments
            WHERE hospital_id=:hospital AND NOT is_deleted
              AND name NOT IN ('OPD','Outpatient Department (OPD)') ORDER BY name
        """, hospital=hospital),
        "doctors": await rows(db, """
            SELECT u.id,u.full_name,u.department,u.is_active,u.is_appointment_applicable,t.tariff_id,t.followup_tariff_id
              FROM public.users u LEFT JOIN public.doctor_service_items t ON (t.hospital_id,t.doctor_id)=(u.hospital_id,u.id)
            WHERE u.hospital_id=:hospital AND u.role='DOCTOR' AND NOT u.is_deleted ORDER BY u.full_name
        """, hospital=hospital),
        "tariffs": await rows(db, """
            SELECT id,service_name,unit_price FROM public.service_tariffs WHERE hospital_id=:hospital
              AND category='OPD_CONSULT' AND is_active ORDER BY service_name
        """, hospital=hospital),
        "schedules": await rows(db, """
            SELECT * FROM public.doctor_schedules WHERE hospital_id=:hospital AND is_active ORDER BY day_of_week,start_time
        """, hospital=hospital),
        "leaves": await rows(db, """
            SELECT * FROM public.doctor_leaves WHERE hospital_id=:hospital AND is_active AND ends_at>now() ORDER BY starts_at
        """, hospital=hospital),
        "followup": await one(db, """
            SELECT appointment_followup_days,appointment_free_followup FROM public.hospitals WHERE id=:hospital
        """, hospital=hospital),
    }


async def update_department(
    db: AsyncSession, actor: AppointmentActor, identifier: UUID, data: DepartmentSettings,
) -> dict:
    saved = await one(db, """
        UPDATE public.departments SET is_active=:is_active,is_appointment_applicable=:is_appointment_applicable
        WHERE hospital_id=:hospital AND id=:id AND NOT is_deleted
        RETURNING id,name,is_active,is_appointment_applicable
    """, hospital=actor["hospital_id"], id=identifier, **data.model_dump())
    if not saved:
        raise HTTPException(404, "Department not found")
    await billing_audit(db, actor["user_id"], "AppointmentDepartment", identifier, data.model_dump())
    return saved


async def lock_doctor(db: AsyncSession, hospital: str, doctor: UUID) -> None:
    await lock(db, f"appointment-doctor:{hospital}:{doctor}")
    if not await one(db, """
        SELECT id FROM public.users WHERE hospital_id=:hospital AND id=:doctor AND role='DOCTOR' AND NOT is_deleted
    """, hospital=hospital, doctor=doctor):
        raise HTTPException(404, "Doctor not found")


async def update_doctor(
    db: AsyncSession, actor: AppointmentActor, doctor: UUID, data: DoctorSettings,
) -> dict:
    hospital = actor["hospital_id"]
    await lock_doctor(db, hospital, doctor)
    if data.is_appointment_applicable and not data.tariff_id:
        raise HTTPException(422, "Assign an active consultation tariff to enable appointments")
    for identifier in {data.tariff_id, data.followup_tariff_id} - {None}:
        if not await one(db, """
            SELECT id FROM public.service_tariffs WHERE hospital_id=:hospital AND id=:id
              AND category='OPD_CONSULT' AND is_active
        """, hospital=hospital, id=identifier):
            raise HTTPException(404, "Consultation tariff not found")
    if data.tariff_id:
        await db.execute(text("""
            INSERT INTO public.doctor_service_items(hospital_id,doctor_id,tariff_id,followup_tariff_id)
            VALUES (:hospital,:doctor,:tariff,:followup) ON CONFLICT(hospital_id,doctor_id)
            DO UPDATE SET tariff_id=EXCLUDED.tariff_id,followup_tariff_id=EXCLUDED.followup_tariff_id
        """), {"hospital": hospital, "doctor": doctor, "tariff": data.tariff_id, "followup": data.followup_tariff_id})
    await db.execute(text("""
        UPDATE public.users SET is_appointment_applicable=:enabled WHERE hospital_id=:hospital AND id=:doctor
    """), {"hospital": hospital, "doctor": doctor, "enabled": data.is_appointment_applicable})
    await billing_audit(db, actor["user_id"], "AppointmentDoctor", doctor, data.model_dump(mode="json"))
    return {"id": doctor, "is_appointment_applicable": data.is_appointment_applicable}


async def save_schedule(
    db: AsyncSession, actor: AppointmentActor, doctor: UUID, data: ScheduleInput,
) -> dict:
    hospital = actor["hospital_id"]
    await lock_doctor(db, hospital, doctor)
    params = {"hospital": hospital, "doctor": doctor, **data.model_dump()}
    current = await one(db, """
        SELECT * FROM public.doctor_schedules WHERE hospital_id=:hospital AND doctor_id=:doctor
          AND day_of_week=:day_of_week AND start_time=:start_time
    """, **params)
    if current and all(current[key] == value for key, value in data.model_dump().items()):
        return current
    if data.is_active and await one(db, """
        SELECT id FROM public.doctor_schedules WHERE hospital_id=:hospital AND doctor_id=:doctor
          AND day_of_week=:day_of_week AND is_active AND start_time<>:start_time
          AND start_time<:end_time AND end_time>:start_time
    """, **params):
        raise HTTPException(409, "This session overlaps another active schedule")
    if current and await one(db, """
        SELECT id FROM public.appointments WHERE hospital_id=:hospital AND doctor_id=:doctor
          AND status IN ('BOOKED','CHECKED_IN','IN_PROGRESS') AND slot_end>now()
          AND extract(isodow FROM preferred_date)=:weekday
          AND timezone('Asia/Kolkata',slot_start)::time>=:start_time
          AND timezone('Asia/Kolkata',slot_start)::time<:previous_end LIMIT 1
    """, **params, weekday=data.day_of_week + 1, previous_end=current["end_time"]):
        raise HTTPException(409, "Reschedule future bookings in this session before changing its hours or capacity")
    saved = await one(db, """
        INSERT INTO public.doctor_schedules(hospital_id,doctor_id,day_of_week,start_time,end_time,
            slot_duration_minutes,max_patients_per_slot,is_active)
        VALUES (:hospital,:doctor,:day_of_week,:start_time,:end_time,:slot_duration_minutes,:max_patients_per_slot,:is_active)
        ON CONFLICT(hospital_id,doctor_id,day_of_week,start_time) DO UPDATE SET end_time=EXCLUDED.end_time,
            slot_duration_minutes=EXCLUDED.slot_duration_minutes,max_patients_per_slot=EXCLUDED.max_patients_per_slot,
            is_active=EXCLUDED.is_active RETURNING *
    """, **params)
    assert saved is not None
    await billing_audit(db, actor["user_id"], "DoctorSchedule", saved["id"], data.model_dump(mode="json"))
    return saved


async def add_leave(db: AsyncSession, actor: AppointmentActor, doctor: UUID, data: LeaveInput) -> dict:
    hospital = actor["hospital_id"]
    await lock_doctor(db, hospital, doctor)
    params = {"hospital": hospital, "doctor": doctor, **data.model_dump()}
    if await one(db, """
        SELECT id FROM public.appointments WHERE hospital_id=:hospital AND doctor_id=:doctor
          AND status IN ('BOOKED','CHECKED_IN','IN_PROGRESS') AND slot_start<:ends_at AND slot_end>:starts_at LIMIT 1
    """, **params):
        raise HTTPException(409, "Reschedule affected appointments before blocking time")
    saved = await one(db, """
        INSERT INTO public.doctor_leaves(hospital_id,doctor_id,starts_at,ends_at)
        VALUES (:hospital,:doctor,:starts_at,:ends_at) RETURNING *
    """, **params)
    assert saved is not None
    await billing_audit(db, actor["user_id"], "DoctorLeave", saved["id"], {}, AuditAction.CREATE)
    return saved


async def remove_leave(db: AsyncSession, actor: AppointmentActor, doctor: UUID, leave: UUID) -> dict:
    await lock_doctor(db, actor["hospital_id"], doctor)
    saved = await one(db, """
        UPDATE public.doctor_leaves SET is_active=false
        WHERE hospital_id=:hospital AND doctor_id=:doctor AND id=:leave RETURNING id
    """, hospital=actor["hospital_id"], doctor=doctor, leave=leave)
    if not saved:
        raise HTTPException(404, "Leave block not found")
    await billing_audit(db, actor["user_id"], "DoctorLeave", leave, {"is_active": False})
    return saved


async def save_followup(db: AsyncSession, actor: AppointmentActor, data: FollowupSettings) -> dict:
    await db.execute(text("""
        UPDATE public.hospitals SET appointment_followup_days=:appointment_followup_days,
            appointment_free_followup=:appointment_free_followup WHERE id=:hospital
    """), {"hospital": actor["hospital_id"], **data.model_dump()})
    await billing_audit(db, actor["user_id"], "AppointmentSettings", actor["hospital_id"], data.model_dump())
    return data.model_dump()
