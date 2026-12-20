"""Optional OPD nurse handover. The encounter remains checked in until the doctor starts."""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from app.api.v1.patients import PatientRoute
from app.core.audit import AuditAction, get_audit_logger
from app.core.database import get_db
from app.core.encryption import encrypt_field
from app.core.rbac import Permission, Role
from app.core.security import get_current_user, require_permissions
from app.models.clinical import ClinicalNote
from app.models.encounter import Encounter
from app.models.patient import Patient
from app.models.user import User
from app.schemas.clinical import ClinicalNoteCreate, VitalsSchema
from app.services.clinical_service import clinical_service, finalize_note
from app.services.encounter_service import OPD_TIMEZONE, encounter_service

router = APIRouter(route_class=PatientRoute, dependencies=[
    Depends(require_permissions(Permission.EMR_READ.value, Permission.ENCOUNTER_READ.value))
])


class Handover(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    patient_id: UUID
    doctor_id: UUID
    vitals: VitalsSchema
    observation: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def measured(self):
        v = self.vitals
        if v.bmi is not None or not v.model_dump(exclude_none=True):
            raise ValueError("Enter measured vitals only. BMI is calculated automatically.")
        if (v.bp_systolic is None) != (v.bp_diastolic is None):
            raise ValueError("Enter both blood pressure readings")
        return self


def today():
    return datetime.now(OPD_TIMEZONE).date()


def eligible(visit):
    when = visit.check_in_time or visit.appointment_time or visit.created_at
    return (visit.encounter_type == "OPD" and visit.status == "CHECKED_IN"
            and when.astimezone(OPD_TIMEZONE).date() == today())


def submitted(hospital):
    return select(func.max(ClinicalNote.finalized_at)).where(
        ClinicalNote.hospital_id == hospital, ClinicalNote.encounter_id == Encounter.id,
        ClinicalNote.note_type == "NURSING", ClinicalNote.finalized_at.is_not(None),
        ClinicalNote.is_deleted.is_(False), ClinicalNote.is_amendment.is_(False),
    ).scalar_subquery()


@router.get("/triage")
async def queue(response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    if user["role"] not in (Role.NURSE, Role.DOCTOR):
        raise HTTPException(403, "Clinical queue access required")
    hid = user["hospital_id"]
    response.headers["Cache-Control"] = "no-store"
    query = select(Encounter, Patient.first_name, Patient.last_name, Patient.registration_number,
                   User.full_name, submitted(hid)).join(Patient, Patient.id == Encounter.patient_id).join(
        User, User.id == Encounter.doctor_id).where(
        Encounter.hospital_id == hid, Patient.hospital_id == hid, User.hospital_id == hid,
        Encounter.is_deleted.is_(False), Patient.is_deleted.is_(False), User.is_deleted.is_(False),
        Encounter.status.in_(["CHECKED_IN", "IN_PROGRESS"] if user["role"] == Role.DOCTOR else ["CHECKED_IN"]),
        Encounter.encounter_type == "OPD",
        func.date(func.timezone("Asia/Kolkata", func.coalesce(
            Encounter.check_in_time, Encounter.appointment_time, Encounter.created_at))) == today(),
    ).order_by(Encounter.check_in_time, Encounter.id)
    if user["role"] == Role.DOCTOR:
        query = query.where(Encounter.doctor_id == user["user_id"])
    rows = await db.execute(query)
    return [{"id": e.id, "patient_id": e.patient_id, "name": f"{first} {last}", "uhid": uhid,
                 "doctor_id": e.doctor_id, "doctor": doctor, "department": e.department,
                 "token": e.token_number, "arrived": e.check_in_time or e.created_at,
                 "priority": e.priority, "ready": ready is not None, "handover_at": ready,
                 "started_at": e.start_time}
            for e, first, last, uhid, doctor, ready in rows]


@router.post("/encounters/{eid}/handover", status_code=201,
             dependencies=[Depends(require_permissions(Permission.EMR_CREATE.value))])
async def handover(eid: UUID, data: Handover, user=Depends(get_current_user), db=Depends(get_db)):
    if user["role"] != Role.NURSE:
        raise HTTPException(403, "Nurse access required")
    visit = await encounter_service.get_encounter(db, str(eid), lock=True)
    clinical_service.check_consultation_access(visit, user)
    if (not eligible(visit) or str(data.patient_id) != str(visit.patient_id)
            or str(data.doctor_id) != str(visit.doctor_id)):
        raise HTTPException(409, "Visit changed. Refresh the queue before continuing.")
    await clinical_service.consultation_patient(db, visit)
    if await db.scalar(select(Encounter.id).where(Encounter.id == visit.id, submitted(user["hospital_id"]).is_not(None))):
        raise HTTPException(409, "Vitals already handed over. Refresh the queue.")
    note = await clinical_service.create_clinical_note(db, ClinicalNoteCreate(
        encounter_id=str(eid), note_type="NURSING", vitals=data.vitals), user["user_id"])
    if data.observation:
        note.attachments = {"triage_observation": encrypt_field(data.observation)}
    finalize_note(note)
    await db.flush()
    logger = await get_audit_logger()
    await logger.log(db, user_id=user["user_id"], action=AuditAction.CREATE, entity_type="NursingHandover",
                     entity_id=str(note.id), new_value={"encounter_id": str(eid)})
    return {"ready": True, "recorded_at": note.finalized_at}


@router.get("/encounters/{eid}/vitals-history")
async def history(eid: UUID, response: Response, user=Depends(get_current_user), db=Depends(get_db)):
    if user["role"] not in (Role.NURSE, Role.DOCTOR):
        raise HTTPException(403, "Clinical access required")
    visit = await encounter_service.get_encounter(db, str(eid))
    clinical_service.check_consultation_access(visit, user)
    if user["role"] == Role.NURSE and not eligible(visit):
        raise HTTPException(409, "Refresh the queue")
    response.headers["Cache-Control"] = "no-store"
    rows = await db.execute(select(ClinicalNote.created_at, ClinicalNote.note_type, ClinicalNote.vitals)
        .join(Encounter, Encounter.id == ClinicalNote.encounter_id)
        .where(Encounter.patient_id == visit.patient_id, Encounter.hospital_id == user["hospital_id"],
               ClinicalNote.hospital_id == user["hospital_id"], Encounter.is_deleted.is_(False),
               ClinicalNote.is_deleted.is_(False), ClinicalNote.finalized_at.is_not(None),
               ClinicalNote.vitals.is_not(None))
        .order_by(ClinicalNote.created_at.desc()).limit(30))
    return [{"at": at, "source": kind, "vitals": v} for at, kind, v in rows if v]
