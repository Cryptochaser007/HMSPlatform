"""Tenant-scoped rendering of signed clinical prescriptions."""

from html import escape
from io import BytesIO
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, A5
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.wasa_security import mask_identifier
from app.models.clinical import ClinicalNote, Prescription, PrescriptionItem, PrescriptionStatus
from app.models.encounter import Encounter
from app.models.patient import Patient
from app.models.registry import HPRPractitioner
from app.models.tenant import Hospital
from app.models.user import User
from app.services.rx_allergy import TENANT

PageSize = Literal["A4", "A5"]


async def render_prescription(db: AsyncSession, rx_id: str, page_size: PageSize) -> bytes:
    result = (await db.execute(select(Prescription, Encounter, Patient, Hospital, User)
        .options(selectinload(Prescription.items.and_(PrescriptionItem.is_deleted.is_(False))))
        .join(Encounter, (Encounter.id == Prescription.encounter_id) & (Encounter.hospital_id == Prescription.hospital_id))
        .join(Patient, (Patient.id == Encounter.patient_id) & (Patient.hospital_id == Encounter.hospital_id))
        .join(Hospital, Hospital.id == Prescription.hospital_id)
        .join(User, (User.id == Prescription.doctor_id) & (User.hospital_id == Prescription.hospital_id))
        .where(Prescription.id == rx_id, Prescription.hospital_id == TENANT,
               Prescription.status.in_([PrescriptionStatus.SIGNED, PrescriptionStatus.DISPENSED]),
               Prescription.is_deleted.is_(False), Patient.is_deleted.is_(False), Encounter.is_deleted.is_(False))
    )).one_or_none()
    if result is None:
        raise HTTPException(404, "Signed prescription not found")
    rx, visit, patient, hospital, doctor = result
    issue_date = rx.signed_at or rx.created_at
    context = rx.clinical_context
    if context is None:
        note = await db.scalar(select(ClinicalNote).where(
            ClinicalNote.encounter_id == rx.encounter_id, ClinicalNote.hospital_id == TENANT,
            ClinicalNote.created_at <= issue_date, ClinicalNote.is_deleted.is_(False),
        ).order_by(ClinicalNote.created_at.desc(), ClinicalNote.id.desc()).limit(1))
        context = {
            "diagnosis": note.assessment if note else None, "icd10_codes": (note.icd_codes or []) if note else [],
            "vitals": (note.vitals or {}) if note else {}, "follow_up_date": visit.follow_up_date,
        }
    registry = None
    if await db.scalar(text("SELECT has_table_privilege(to_regclass('public.hpr_practitioners'), 'SELECT')")):
        registry = await db.scalar(select(HPRPractitioner).where(
            HPRPractitioner.user_id == doctor.id, HPRPractitioner.hospital_id == TENANT,
            HPRPractitioner.is_deleted.is_(False),
        ).order_by(HPRPractitioner.synced_at.desc().nullslast(), HPRPractitioner.id).limit(1))
    registration = doctor.registration_number or (registry.registration_number if registry else None)
    abha = mask_identifier(patient.abha_id) if get_settings().ABDM_ENABLED and patient.abha_id else None
    return await run_in_threadpool(
        _render, page_size, str(hospital.name), doctor.full_name, registration, registry.hpr_id if registry else None,
        f"{patient.first_name} {patient.last_name}".strip(), str(patient.registration_number), abha,
        issue_date.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y"), context, rx.items, rx.notes,
    )


def _render(
    page_size: PageSize, hospital: str, doctor: str, registration: str | None, hpr: str | None,
    patient: str, uhid: str, abha: str | None, issue_date: str, clinical: dict, items: list[Any],
    notes: str | None,
) -> bytes:
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4 if page_size == "A4" else A5, title="Clinical prescription",
                                 leftMargin=28, rightMargin=28, topMargin=30, bottomMargin=30)
    styles = getSampleStyleSheet()

    def para(value: object, style: str = "Normal") -> Paragraph:
        return Paragraph(escape(str(value)).replace("\\n", "<br/>"), styles[style])

    content: list[Any] = [
        para(hospital, "Title"), para("Clinical prescription", "Heading1"), para(f"Issued: {issue_date}"),
        para(f"Prescriber: {doctor}"), para(f"Patient: {patient} | UHID: {uhid}"),
    ]
    for label, detail in (
        ("Medical registration", registration), ("HPR ID", hpr), ("ABHA", abha),
        ("Diagnosis", clinical.get("diagnosis")), ("ICD-10", ", ".join(clinical.get("icd10_codes") or [])),
    ):
        if detail:
            content.append(para(f"{label}: {detail}"))
    vitals = clinical.get("vitals") or {}
    readings = [f"{label} {vitals[key]}{unit}" for key, label, unit in (
        ("temperature", "Temp", " °C"), ("bp_systolic", "Systolic", " mmHg"),
        ("bp_diastolic", "Diastolic", " mmHg"), ("pulse", "Pulse", " bpm"), ("spo2", "SpO2", "%"),
        ("respiratory_rate", "Resp. rate", "/min"), ("weight", "Weight", " kg"), ("height", "Height", " cm"),
    ) if vitals.get(key) is not None]
    if readings:
        content.append(para("Vitals: " + " | ".join(readings)))
    content.append(para("Medicines", "Heading2"))
    rows = [[para(label) for label in ("Drug", "Dosage", "Frequency / timing", "Days", "Instructions")]]
    for item in items:
        rows.append([para(item.drug_name), para(f"{item.dosage} / {item.route}"),
                     para(" / ".join((item.frequency, *item.meal_timing))), para(item.duration_days),
                     para(item.instructions or "-")])
    content.append(Table(rows, colWidths=[document.width * fraction for fraction in (.26, .18, .22, .10, .24)],
                         repeatRows=1, splitInRow=1, style=TableStyle([
                             ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0f2fe")),
                             ("VALIGN", (0, 0), (-1, -1), "TOP"),
                             ("LINEBELOW", (0, 0), (-1, -1), .35, colors.HexColor("#cbd5e1")),
                         ])))
    if notes:
        content.append(para(f"Notes: {notes}"))
    if clinical.get("follow_up_date"):
        content.append(para(f"Follow-up: {clinical['follow_up_date']}"))
    document.build(content)
    return buffer.getvalue()
