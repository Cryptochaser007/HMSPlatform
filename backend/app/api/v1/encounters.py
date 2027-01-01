"""OPD and IPD Encounter management and clinic queue endpoints."""

from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.database import get_db
from app.core.dependencies import PaginationParams, get_pagination
from app.core.rbac import Permission, Role, has_permission
from app.core.security import get_current_user, require_permissions
from app.models.patient import Patient
from app.schemas.clinical import ConsultationContext
from app.schemas.encounter import (
    AppointmentSlot,
    AssignableDoctor,
    EncounterCreate,
    EncounterListResponse,
    EncounterResponse,
    EncounterUpdate,
    QueueResponse,
    TokenResolution,
)
from app.services.clinical_service import clinical_service
from app.services.encounter_service import encounter_service
from app.services.token_resolution import REVIEW_ROLES, resolve_token

router = APIRouter(prefix="/encounters", tags=["OPD & IPD Encounters"])


@router.post(
    "/",
    response_model=EncounterResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_CREATE.value))],
)
async def create_encounter(
    data: EncounterCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EncounterResponse:
    """Create a new walk-in or inpatient encounter."""
    encounter = await encounter_service.create_encounter(db, data, current_user["hospital_id"])

    logger = await get_audit_logger()
    await logger.log(
        db,
        user_id=current_user["user_id"],
        action=AuditAction.CREATE,
        entity_type="Encounter",
        entity_id=str(encounter.id),
        new_value={"type": encounter.encounter_type, "token": encounter.token_number},
    )
    return EncounterResponse.model_validate(encounter)


@router.get(
    "/",
    response_model=EncounterListResponse,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_READ.value))],
)
async def list_encounters(
    response: Response,
    current_user: dict[str, Any] = Depends(get_current_user),
    department: str | None = Query(None),
    doctor_id: str | None = Query(None),
    encounter_type: str | None = Query(None),
    status_filter: str | None = Query(None),
    target_date: date | None = Query(None),
    waiting_scope: Literal["today", "earlier"] | None = Query(None),
    pagination: PaginationParams = Depends(get_pagination),
    db: AsyncSession = Depends(get_db),
) -> EncounterListResponse:
    """List encounters filtered by department, doctor, status, or date."""
    res = await encounter_service.list_encounters(
        db,
        page=pagination.page,
        page_size=pagination.page_size,
        department=department,
        doctor_id=doctor_id,
        encounter_type=encounter_type,
        status_filter=status_filter,
        date_filter=target_date,
        waiting_scope=waiting_scope,
    )
    items = [EncounterResponse.model_validate(e) for e in res["items"]]
    response.headers["Cache-Control"] = "private, no-store"
    role = Role(current_user["role"])
    live_queue = (
        encounter_type == "OPD" and target_date is not None and waiting_scope is None
        and role in REVIEW_ROLES | {Role.DOCTOR, Role.NURSE}
        and has_permission(role, Permission.PATIENT_READ)
    )
    if items and (live_queue or (waiting_scope == "earlier" and role in REVIEW_ROLES)):
        rows = await db.execute(select(
            Patient.id, Patient.first_name, Patient.last_name, Patient.registration_number
        ).where(Patient.hospital_id == current_user["hospital_id"], Patient.is_deleted.is_(False),
                Patient.id.in_([item.patient_id for item in items])))
        patients = {str(row.id): row for row in rows}
        for item in items:
            if patient := patients.get(str(item.patient_id)):
                item.patient_name = f"{patient.first_name} {patient.last_name}".strip()
                item.uhid = patient.registration_number
    return EncounterListResponse(
        items=items,
        total=res["total"],
        page=res["page"],
        page_size=res["page_size"],
    )


@router.get(
    "/assignable-doctors",
    response_model=list[AssignableDoctor],
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_CREATE.value))],
)
async def list_assignable_doctors(
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, str | None]]:
    return await encounter_service.list_assignable_doctors(db, current_user["hospital_id"])


@router.get(
    "/{encounter_id}",
    response_model=EncounterResponse,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_READ.value))],
)
async def get_encounter(
    encounter_id: str,
    db: AsyncSession = Depends(get_db),
) -> EncounterResponse:
    """Get single encounter details."""
    encounter = await encounter_service.get_encounter(db, encounter_id)
    return EncounterResponse.model_validate(encounter)


@router.put(
    "/{encounter_id}",
    response_model=EncounterResponse,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_UPDATE.value))],
)
async def update_encounter(
    encounter_id: str,
    data: EncounterUpdate,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EncounterResponse:
    """Update encounter notes, room assignment, or follow-up date."""
    if data.status in {"IN_PROGRESS", "COMPLETED"} and current_user["role"] not in {
        Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN,
    }:
        raise HTTPException(409, "Use the consultation start or sign-off action")
    encounter = await encounter_service.update_encounter(db, encounter_id, data)
    if data.status:
        await log_status(db, current_user, encounter)
    return EncounterResponse.model_validate(encounter)


async def log_status(db: AsyncSession, user: dict, encounter) -> None:
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="Encounter",
        entity_id=encounter.id, new_value={"status": encounter.status},
    )


@router.post(
    "/{encounter_id}/check-in",
    response_model=EncounterResponse,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_UPDATE.value))],
)
async def check_in_patient(
    encounter_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EncounterResponse:
    """Check in patient on arrival and allocate sequential OPD token."""
    encounter = await encounter_service.check_in(db, encounter_id)
    await log_status(db, current_user, encounter)
    return EncounterResponse.model_validate(encounter)


@router.post(
    "/{encounter_id}/start",
    response_model=ConsultationContext,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_UPDATE.value, Permission.EMR_READ.value))],
)
async def start_consultation(
    encounter_id: UUID,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConsultationContext:
    """Doctor marks encounter as IN_PROGRESS when starting patient examination."""
    encounter = await encounter_service.get_encounter(db, str(encounter_id), lock=True)
    clinical_service.check_consultation_access(encounter, current_user)
    if current_user["role"] not in {Role.DOCTOR, Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN}:
        raise HTTPException(403, "Only the assigned doctor or an administrator can start the consultation")
    if encounter.status != "IN_PROGRESS":
        encounter = await encounter_service.start_consultation(db, str(encounter_id), current_user["user_id"])
        await log_status(db, current_user, encounter)
    return await clinical_service.consultation_context(db, encounter, current_user)


@router.post(
    "/{encounter_id}/complete",
    response_model=EncounterResponse,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_UPDATE.value))],
)
async def complete_consultation(
    encounter_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EncounterResponse:
    """Conclude encounter and mark status COMPLETED."""
    if current_user["role"] not in {Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN}:
        raise HTTPException(409, "Use the clinical consultation sign-off action")
    encounter = await encounter_service.complete_encounter(db, encounter_id)
    await log_status(db, current_user, encounter)
    return EncounterResponse.model_validate(encounter)


@router.get(
    "/queue/{department}",
    response_model=list[QueueResponse],
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_READ.value))],
)
async def get_opd_queue(
    department: str,
    db: AsyncSession = Depends(get_db),
) -> list[QueueResponse]:
    """Get active live queue tokens and estimated wait times for a department."""
    queue = await encounter_service.get_queue(db, department)
    return [QueueResponse(**item) for item in queue]


@router.get(
    "/appointments/slots",
    response_model=AppointmentSlot,
    dependencies=[Depends(require_permissions(Permission.ENCOUNTER_READ.value))],
)
async def get_available_appointment_slots(
    doctor_id: str = Query(...),
    target_date: date = Query(...),
    db: AsyncSession = Depends(get_db),
) -> AppointmentSlot:
    """Return the available slots from the appointment schedule in the legacy format."""
    slots = await encounter_service.get_appointment_slots(db, doctor_id, target_date)
    return AppointmentSlot(**slots)



@router.post("/{encounter_id}/resolve-token",
             dependencies=[Depends(require_permissions(Permission.ENCOUNTER_UPDATE.value))])
async def resolve_prior_checkin(
    encounter_id: UUID, data: TokenResolution,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await resolve_token(db, current_user, str(encounter_id), data)


@router.get("/{encounter_id}/opd-card.pdf", response_class=Response)
async def print_opd_card(
    encounter_id: UUID, page_size: Literal["A4", "A5"] = "A4",
    current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Response:
    from app.services.opd_card import consultation_card

    pdf = await consultation_card(db, str(encounter_id), current_user, page_size)
    await (await get_audit_logger()).log(
        db, user_id=current_user["user_id"], action=AuditAction.PRINT,
        entity_type="OPDCard", entity_id=str(encounter_id), new_value={"size": page_size},
    )
    return Response(pdf, media_type="application/pdf", headers={
        "Cache-Control": "private, no-store", "Content-Disposition": 'inline; filename="opd-card.pdf"',
    })


@router.get("/counter/{patient_id}/today", dependencies=[Depends(require_permissions(Permission.ENCOUNTER_CREATE.value))])
async def counter_today(
    patient_id: UUID, response: Response, current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    response.headers["Cache-Control"] = "private, no-store"
    return await encounter_service.counter_visits(db, current_user["hospital_id"], str(patient_id))
