"""Appointment booking, OPD check-in, staff settings, and invitation links."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from jose import JWTError, jwt
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.patients import PatientRoute
from app.core.audit import AuditAction
from app.core.config import get_settings
from app.core.database import get_db
from app.core.encryption import decrypt_field, encrypt_field
from app.core.rbac import Permission, Role, has_permission
from app.core.security import get_current_user, require_permissions
from app.models.appointment import AppointmentActor, AppointmentStatus
from app.schemas.appointment import (
    AppointmentBooking,
    DepartmentSettings,
    DoctorSettings,
    ExternalReferrerInput,
    FollowupSettings,
    InvitationInput,
    LeaveInput,
    OnlineRequest,
    ScheduleInput,
    SlotSelection,
)
from app.schemas.patient import PatientSearchParams
from app.services import appointment_settings
from app.services.appointment_service import appointment_service, one, rows, today
from app.services.billing_service import billing_audit
from app.services.patient_service import patient_service

router = APIRouter(prefix="/appointments", tags=["Appointments & Visit Management"], route_class=PatientRoute)
Read = Depends(require_permissions(Permission.ENCOUNTER_READ.value, Permission.PATIENT_READ.value))
Book = Depends(require_permissions(Permission.ENCOUNTER_CREATE.value, Permission.PATIENT_READ.value))
Update = Depends(require_permissions(Permission.ENCOUNTER_UPDATE.value, Permission.PATIENT_READ.value))
Manage = Depends(require_permissions(Permission.USER_MANAGE.value))
Db = Annotated[AsyncSession, Depends(get_db)]


def caller(user: Annotated[dict, Depends(get_current_user)]) -> AppointmentActor:
    return cast(AppointmentActor, user)


Actor = Annotated[AppointmentActor, Depends(caller)]


def visit_view(user: AppointmentActor, item: dict) -> dict:
    if user["role"] in {Role.SUPER_ADMIN, Role.HOSPITAL_ADMIN, Role.BILLING_CLERK}:
        return item
    return {k: v for k, v in item.items() if k not in {"bill_id", "total_amount", "cash_change"}}



@router.get("/eligible-doctors", dependencies=[Read])
async def eligible_doctors(user: Actor, db: Db) -> list[dict]:
    return await appointment_service.eligible(db, user["hospital_id"])


@router.get("/filters", dependencies=[Read])
async def appointment_filters(user: Actor, db: Db) -> dict:
    options = await rows(db, """
        SELECT DISTINCT u.id,u.full_name AS doctor_name,d.id AS department_id,d.name AS department
        FROM public.appointments a
        JOIN public.users u ON (u.hospital_id,u.id)=(a.hospital_id,a.doctor_id)
        JOIN public.departments d ON (d.hospital_id,d.id)=(a.hospital_id,a.department_id)
        WHERE a.hospital_id=:hospital ORDER BY d.name,u.full_name
    """, hospital=user["hospital_id"])
    return {"options": options}


@router.get("/doctors/{doctor_id}/slots", dependencies=[Read])
async def slots(doctor_id: UUID, date: date, user: Actor, db: Db) -> dict:
    return await appointment_service.slots(db, user["hospital_id"], str(doctor_id), date)


@router.get("/follow-up", dependencies=[Book])
async def follow_up(patient_id: UUID, doctor_id: UUID, visit_date: date, user: Actor, db: Db) -> dict:
    hospital = user["hospital_id"]
    patient = await patient_service.get_patient(db, str(patient_id), summary=True)
    profile = await appointment_service.doctor(db, hospital, str(doctor_id))
    eligible, free = await appointment_service.followup(db, hospital, patient.id, profile, visit_date)
    fee = None
    if eligible and profile["followup_tariff_id"]:
        fee = await one(db, """
            SELECT service_name,unit_price,gst_percentage FROM public.service_tariffs
            WHERE hospital_id=:hospital AND id=:id AND is_active AND category='OPD_CONSULT'
        """, hospital=hospital, id=profile["followup_tariff_id"])
    return {"eligible": eligible, "free": free, "tariff": fee,
            "membership_discount_percent": patient.effective_discount}


@router.get("/", dependencies=[Read])
async def list_appointments(
    user: Actor, db: Db, day: date | None = None, department_id: UUID | None = None,
    doctor_id: UUID | None = None, status: AppointmentStatus | None = None,
    page: int = Query(1, ge=1, le=10000), visits_only: bool = False,
) -> dict:
    items = await appointment_service.list(
        db, user["hospital_id"], day, department_id, doctor_id, status, None, page, visits_only,
    )
    return {"items": [visit_view(user, item) for item in items[:50]], "has_more": len(items) > 50}


@router.post("/search", dependencies=[Read])
async def search_appointments(
    data: PatientSearchParams, user: Actor, db: Db, day: date | None = None, department_id: UUID | None = None,
    doctor_id: UUID | None = None, status: AppointmentStatus | None = None,
    page: int = Query(1, ge=1, le=10000), visits_only: bool = False,
) -> dict:
    items = await appointment_service.list(
        db, user["hospital_id"], day, department_id, doctor_id, status, data.query, page, visits_only,
    )
    return {"items": [visit_view(user, item) for item in items[:50]], "has_more": len(items) > 50}


@router.post("/", status_code=201, dependencies=[Book])
async def book(data: AppointmentBooking, user: Actor, db: Db) -> dict:
    try:
        item = await appointment_service.book(db, user, data)
        result = visit_view(user, item)
        if user["role"] == Role.FRONT_DESK and data.payment_method:
            from app.services.desk_access import access
            await access(db, user, "desk_collect")
            result["cash_change"] = item.get("cash_change")
        return result
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"23505", "23503"}:
            raise HTTPException(409, "The booking conflicts with another change. Refresh and try again") from None
        raise


@router.post("/{appointment_id}/check-in", dependencies=[Update])
async def check_in(appointment_id: UUID, user: Actor, db: Db) -> dict:
    return visit_view(user, await appointment_service.act(db, user, appointment_id, "check-in"))


@router.post("/{appointment_id}/reschedule", dependencies=[Update, Book])
async def reschedule(appointment_id: UUID, data: SlotSelection, user: Actor, db: Db) -> dict:
    return visit_view(user, await appointment_service.act(db, user, appointment_id, "reschedule", data.slot_start))


@router.post("/{appointment_id}/cancel", dependencies=[Update])
async def cancel(appointment_id: UUID, user: Actor, db: Db) -> dict:
    return visit_view(user, await appointment_service.act(db, user, appointment_id, "cancel"))


@router.post("/{appointment_id}/no-show", dependencies=[Update])
async def no_show(appointment_id: UUID, user: Actor, db: Db) -> dict:
    return visit_view(user, await appointment_service.act(db, user, appointment_id, "no-show"))


@router.get("/referrers", dependencies=[Book])
async def referrers(user: Actor, db: Db) -> dict:
    hospital = user["hospital_id"]
    external = await rows(db, """
        SELECT id,name FROM public.external_referrers WHERE hospital_id=:hospital ORDER BY created_at DESC LIMIT 500
    """, hospital=hospital)
    for row in external:
        row["name"] = decrypt_field(row["name"])
    return {
        "external": sorted(external, key=lambda row: row["name"].casefold()),
        "internal": await rows(db, """
            SELECT id,full_name AS name FROM public.users WHERE hospital_id=:hospital AND is_active
              AND NOT is_deleted AND role<>'SUPER_ADMIN' ORDER BY full_name LIMIT 500
        """, hospital=hospital),
    }


@router.post("/referrers", dependencies=[Book], status_code=201)
async def add_referrer(data: ExternalReferrerInput, user: Actor, db: Db) -> dict:
    result = await one(db, """
        INSERT INTO public.external_referrers(hospital_id,name,contact)
        VALUES (:hospital,:name,:contact) RETURNING id,name
    """, hospital=user["hospital_id"], name=encrypt_field(data.name),
        contact=encrypt_field(data.contact) if data.contact else None)
    assert result is not None
    await billing_audit(db, user["user_id"], "ExternalReferrer", result["id"], {}, AuditAction.CREATE)
    return {**result, "name": data.name}


@router.get("/settings", dependencies=[Manage])
async def get_settings_view(user: Actor, db: Db) -> dict:
    return await appointment_settings.settings(db, user["hospital_id"])


@router.put("/settings", dependencies=[Manage])
async def configure_followup(data: FollowupSettings, user: Actor, db: Db) -> dict:
    return await appointment_settings.save_followup(db, user, data)


@router.put("/departments/{department_id}", dependencies=[Manage])
async def configure_department(department_id: UUID, data: DepartmentSettings, user: Actor, db: Db) -> dict:
    return await appointment_settings.update_department(db, user, department_id, data)


@router.put("/doctors/{doctor_id}/eligibility", dependencies=[Manage])
async def configure_doctor(doctor_id: UUID, data: DoctorSettings, user: Actor, db: Db) -> dict:
    return await appointment_settings.update_doctor(db, user, doctor_id, data)


@router.post("/doctors/{doctor_id}/schedules", dependencies=[Manage])
async def save_schedule(doctor_id: UUID, data: ScheduleInput, user: Actor, db: Db) -> dict:
    return await appointment_settings.save_schedule(db, user, doctor_id, data)


@router.post("/doctors/{doctor_id}/leaves", dependencies=[Manage], status_code=201)
async def add_leave(doctor_id: UUID, data: LeaveInput, user: Actor, db: Db) -> dict:
    return await appointment_settings.add_leave(db, user, doctor_id, data)


@router.delete("/doctors/{doctor_id}/leaves/{leave_id}", dependencies=[Manage])
async def remove_leave(doctor_id: UUID, leave_id: UUID, user: Actor, db: Db) -> dict:
    return await appointment_settings.remove_leave(db, user, doctor_id, leave_id)


@router.post("/invitations", dependencies=[Book], status_code=201)
async def create_invitation(data: InvitationInput, user: Actor, db: Db) -> dict:
    patient = await patient_service.get_patient(db, str(data.patient_id), summary=True)
    settings = get_settings()
    identifier = str(uuid4())
    now = datetime.now(UTC)
    token = jwt.encode({
        "type": "appointment_invite", "sub": str(patient.id), "jti": identifier, "iss": "hms:appointments",
        "hospital_id": user["hospital_id"], "created_by": user["user_id"],
        "iat": now, "exp": now + timedelta(hours=24),
    }, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    await billing_audit(db, user["user_id"], "AppointmentInvitation", identifier, {}, AuditAction.CREATE)
    return {"invitation": token}


@router.post("/online-requests", status_code=201)
async def submit_online(data: OnlineRequest, db: Db) -> dict:
    settings = get_settings()
    try:
        claims = jwt.decode(data.invitation, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM],
                            issuer="hms:appointments", options={"require_exp": True, "require_iss": True})
        if claims["type"] != "appointment_invite":
            raise ValueError
        hospital, identifier, patient, actor = (str(UUID(claims[key])) for key in ("hospital_id", "jti", "sub", "created_by"))
    except (JWTError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(401, "Appointment invitation has expired or is invalid") from exc
    if not today() <= data.preferred_date <= today() + timedelta(days=365):
        raise HTTPException(422, "Choose a date within the next year")
    await db.execute(text("""
        SELECT set_config('app.current_hospital_id',:hospital,true),set_config('app.hospital_id',:hospital,true),
            set_config('app.is_superadmin','false',true)
    """), {"hospital": hospital})
    staff = await one(db, """
        SELECT role FROM public.users WHERE id=:actor AND hospital_id=:hospital AND is_active AND NOT is_deleted
    """, actor=actor, hospital=hospital)
    if not staff or not has_permission(Role(staff["role"]), Permission.ENCOUNTER_CREATE):
        raise HTTPException(401, "Appointment invitation has expired or is invalid")
    registered = await one(db, """
        SELECT p.id FROM public.patients p JOIN public.hospitals h ON h.id=p.hospital_id AND h.is_active
        WHERE p.id=:patient AND p.hospital_id=:hospital AND NOT p.is_deleted
    """, patient=patient, hospital=hospital)
    if not registered:
        raise HTTPException(401, "Appointment invitation has expired or is invalid")
    created = await one(db, """
        INSERT INTO public.appointments(id,hospital_id,patient_id,preferred_date,status,visit_type,remarks)
        VALUES (:id,:hospital,:patient,:day,'PENDING','ONLINE_BOOKING',:remarks)
        ON CONFLICT(id) DO NOTHING RETURNING id
    """, id=identifier, hospital=hospital, patient=patient, day=data.preferred_date,
        remarks=encrypt_field(data.remarks) if data.remarks else None)
    if created:
        await billing_audit(db, None, "OnlineAppointmentRequest", identifier,
                            {"channel": "invitation"}, AuditAction.CREATE)
    return {"accepted": True}
