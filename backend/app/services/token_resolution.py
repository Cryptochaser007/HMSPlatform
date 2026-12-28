from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.rbac import Role
from app.models.billing import Bill
from app.models.clinical import ClinicalNote
from app.models.encounter import Encounter, EncounterStatus
from app.models.patient import Patient
from app.models.user import User
from app.schemas.encounter import TokenResolution
from app.services.billing_service import billing_service
from app.services.departments import doctor_department
from app.services.encounter_service import OPD_TIMEZONE, encounter_service

REVIEW_ROLES = {Role.FRONT_DESK, Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN}


async def resolve_token(db: AsyncSession, actor: dict, eid: str, request: TokenResolution) -> dict:
    """Resolve a specific prior check-in once, keeping the encounter and billing link."""
    if actor["role"] not in REVIEW_ROLES:
        raise HTTPException(403, "OPD token management access required")
    reasons = {
        "NO_SHOW": {"NOT_PRESENT", "LEFT_BEFORE_CONSULTATION"},
        "CANCELLED": {"PATIENT_REQUEST", "DUPLICATE_CHECK_IN"},
        "REISSUE": {"RETURNED_FOR_VISIT"},
    }
    if request.reason not in reasons[request.action]:
        raise HTTPException(422, "Select a valid reason for this action.")
    hid = actor["hospital_id"]
    visit = await encounter_service.get_encounter(db, eid, lock=True)
    if str(visit.hospital_id) != str(hid):
        raise HTTPException(404, "Encounter not found")
    now = datetime.now(UTC)
    today = now.astimezone(OPD_TIMEZONE).date()
    arrival = visit.check_in_time or visit.appointment_time or visit.created_at
    if (visit.encounter_type != "OPD" or visit.status != "CHECKED_IN" or visit.start_time or visit.end_time
            or arrival.astimezone(OPD_TIMEZONE).date() >= today or arrival != request.arrival
            or visit.patient_id != str(request.patient_id) or visit.token_number != request.token_number):
        raise HTTPException(409, "This check-in is no longer eligible. Refresh the queue.")
    if not await db.scalar(select(Patient.id).where(
        Patient.id == visit.patient_id, Patient.hospital_id == hid, Patient.is_deleted.is_(False)
    ).with_for_update()):
        raise HTTPException(409, "Review the patient registration first.")
    if await db.scalar(select(ClinicalNote.id).where(
        ClinicalNote.hospital_id == hid, ClinicalNote.encounter_id == eid, ClinicalNote.is_deleted.is_(False)
    ).limit(1)):
        raise HTTPException(409, "Clinical documentation exists. Refer this visit to the assigned doctor.")
    appointment = (await db.execute(text("""
        SELECT id,status,bill_id FROM public.appointments
        WHERE hospital_id=:hid AND encounter_id=:eid FOR UPDATE
    """), {"hid": hid, "eid": eid})).mappings().one_or_none()
    bill_ids = list((await db.scalars(select(Bill.id).where(
        Bill.hospital_id == hid, Bill.encounter_id == eid, Bill.is_deleted.is_(False)
    ))).all())
    if (len(bill_ids) > 1 or (appointment and (appointment["status"] != "CHECKED_IN"
            or str(appointment["bill_id"]) != str(bill_ids[0] if bill_ids else None)))):
        raise HTTPException(409, "Appointment or invoice needs administrator review.")
    bill = await billing_service.get_bill(db, bill_ids[0], for_update=True) if bill_ids else None
    if bill and (bill.patient_id != visit.patient_id or bill.bill_type != "OPD"
                 or bill.payment_status in {"CANCELLED", "REFUNDED"}):
        raise HTTPException(409, "Invoice needs administrator review.")
    old = {"token_number": visit.token_number, "arrival": arrival.isoformat(), "status": "CHECKED_IN"}
    if request.action == "REISSUE":
        doctor = (await db.execute(encounter_service._assignable_doctors(hid).where(
            # Recheck the original assignment before issuing a fresh queue position.
            User.id == visit.doctor_id
        ))).one_or_none()
        if not doctor or await doctor_department(db, hid, doctor.department) != visit.department:
            raise HTTPException(409, "Check the doctor's current department and availability.")
        if await db.scalar(select(Encounter.id).where(
            Encounter.hospital_id == hid, Encounter.patient_id == visit.patient_id,
            Encounter.department == visit.department, Encounter.id != eid,
            Encounter.encounter_type == "OPD", Encounter.is_deleted.is_(False),
            Encounter.status.in_(["CHECKED_IN", "IN_PROGRESS"]),
            func.date(func.timezone("Asia/Kolkata", func.coalesce(
                Encounter.check_in_time, Encounter.appointment_time, Encounter.created_at))) == today,
        ).limit(1)):
            raise HTTPException(409, "This patient already has an active visit in this department today.")
        token = await encounter_service._get_next_token(db, visit.department, hid, exclude=visit.token_number)
        visit.token_number = token
        visit.check_in_time = now
    else:
        if bill:
            if actor["role"] == Role.FRONT_DESK:
                raise HTTPException(403, "An administrator must review visits with invoices.")
            if (bill.payment_status != "PENDING" or bill.payments or len(bill.items) != 1
                    or bill.items[0].item_type != "CONSULTATION"):
                raise HTTPException(409, "Payment history or other charges require billing review.")
            await billing_service.cancel_bill(db, bill.id, actor["user_id"])
        if appointment:
            await db.execute(text("""
                UPDATE public.appointments SET status=:state,updated_at=now()
                WHERE hospital_id=:hid AND id=:aid
            """), {"state": request.action, "hid": hid, "aid": appointment["id"]})
        visit.status = EncounterStatus.CANCELLED
    await db.flush()
    result = {"action": request.action, "token_number": visit.token_number,
              "arrival": (visit.check_in_time or arrival).isoformat(), "status": visit.status.value}
    await (await get_audit_logger()).log(
        db, user_id=actor["user_id"], action=AuditAction.UPDATE, entity_type="Encounter",
        entity_id=eid, old_value=old, new_value={**result, "reason": request.reason},
    )
    return result
