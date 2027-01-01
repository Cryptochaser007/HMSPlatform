"""Tenant-scoped rendering of signed clinical prescriptions."""

from html import escape
from io import BytesIO
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, A5
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.wasa_security import mask_identifier
from app.models.clinical import ClinicalNote, Prescription, PrescriptionItem, PrescriptionStatus
from app.models.encounter import Encounter
from app.models.patient import Patient
from app.models.tenant import Hospital
from app.models.user import User
from app.services.letterhead import banner, demographics, header_for
from app.services.rx_allergy import TENANT

PageSize = Literal["A4", "A5"]


class _MedicineTable(Table):
    def split(self, availWidth: float, availHeight: float) -> list[Flowable]:
        parts = super().split(availWidth, availHeight)
        if len(parts) == 2:
            # The continuation repeats its header. Keep it off the current sheet.
            return [parts[0], PageBreak(), parts[1]]
        return parts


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
    if get_settings().ABDM_ENABLED and hospital.abdm_env != "MOCK":
        from app.abdm.m4_evidence import binding, professional
        try:
            adapter = binding()
        except HTTPException:
            adapter = None
        if adapter and await db.scalar(text("SELECT has_table_privilege(to_regclass('public.hpr_practitioners'), 'SELECT')")):
            registry = await professional(db, adapter, doctor.id)
    registration = doctor.registration_number
    abha = mask_identifier(patient.abha_id) if get_settings().ABDM_ENABLED and patient.abha_id else None
    return await run_in_threadpool(
        _render, page_size, str(hospital.name), doctor.full_name, registration, registry.hpr_id if registry else None,
        f"{patient.first_name} {patient.last_name}".strip(), str(patient.registration_number), abha,
        issue_date.astimezone(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y"), context, rx.items, rx.notes,
        await header_for(db, hospital.id),
        demographics(patient.date_of_birth, patient.gender, issue_date.astimezone(ZoneInfo("Asia/Kolkata")).date()),
    )


def _render(
    page_size: PageSize, hospital: str, doctor: str, registration: str | None, hpr: str | None,
    patient: str, uhid: str, abha: str | None, issue_date: str, clinical: dict, items: list[Any],
    notes: str | None, header: bytes | None = None, details: str = "",
) -> bytes:
    buffer = BytesIO()
    compact = page_size == "A5"
    margin = 22 if compact else 34
    document = SimpleDocTemplate(
        buffer, pagesize=A5 if compact else A4, title="Clinical prescription",
        leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=36,
    )
    # SimpleDocTemplate gives its frame 6 pt of padding on each side.
    content_width = document.width - 12
    ink = colors.HexColor("#14283A")
    muted = colors.HexColor("#43566A")
    accent = colors.HexColor("#10637C")
    line = colors.HexColor("#CBD7E0")
    light = colors.HexColor("#EDF4F7")
    body_size = 9 if compact else 10
    body = ParagraphStyle("Rx body", fontName="Helvetica", fontSize=body_size,
                          leading=body_size + 3, textColor=ink)
    bold = ParagraphStyle("Rx emphasis", parent=body, fontName="Helvetica-Bold")
    label = ParagraphStyle("Rx label", parent=bold, textColor=muted, fontSize=8, leading=11)
    title = ParagraphStyle("Rx title", parent=bold, fontSize=20 if compact else 24,
                           leading=24 if compact else 29)
    heading = ParagraphStyle("Rx section", parent=bold, fontSize=11 if compact else 12,
                             leading=15, spaceBefore=8 if compact else 12, spaceAfter=4, keepWithNext=True)
    issued_label = ParagraphStyle("Rx issue label", parent=label, alignment=TA_RIGHT)
    issued_date = ParagraphStyle("Rx issue date", parent=bold, alignment=TA_RIGHT)

    def para(value: object, style: ParagraphStyle = body) -> Paragraph:
        value_text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\\n", "\n")
        return Paragraph(escape(value_text).replace("\n", "<br/>"), style)

    # Generated IDs carry their own label. Keep legacy registration numbers identifiable.
    registration_id = uhid.strip()
    display_uhid = registration_id if registration_id.upper().startswith("UHID") else f"UHID {registration_id}"
    identity_patient = [para("Patient", label), para(patient, bold), para(display_uhid)]
    if details:
        identity_patient.append(para(details))
    if abha:
        identity_patient.append(para(f"ABHA {abha}"))
    identity_prescriber = [para("Prescriber", label), para(doctor, bold)]
    if registration:
        identity_prescriber.append(para(f"Medical registration {registration}"))
    if hpr:
        identity_prescriber.append(para(f"HPR ID {hpr}"))

    content: list[Flowable] = [
        *banner(header, document),
        Table([[[para(hospital, bold), para("Clinical prescription", title)],
                [para("Issued", issued_label), para(issue_date, issued_date)]]],
              colWidths=[content_width * .72, content_width * .28], hAlign="LEFT", style=TableStyle([
                  ("VALIGN", (0, 0), (-1, -1), "TOP"),
                  ("LEFTPADDING", (0, 0), (-1, -1), 0),
                  ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                  ("TOPPADDING", (0, 0), (-1, -1), 0),
                  ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
              ])),
        HRFlowable(width="100%", thickness=1.1, color=accent, spaceAfter=7 if compact else 9),
        Table([[identity_patient, identity_prescriber]], colWidths=[content_width / 2] * 2,
              hAlign="LEFT", style=TableStyle([
                  ("BACKGROUND", (0, 0), (-1, -1), light),
                  ("VALIGN", (0, 0), (-1, -1), "TOP"),
                  ("LEFTPADDING", (0, 0), (-1, -1), 9),
                  ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                  ("TOPPADDING", (0, 0), (-1, -1), 7),
                  ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                  ("LINEBEFORE", (1, 0), (1, 0), .45, line),
              ])),
    ]

    vitals = clinical.get("vitals") or {}
    readings = []
    systolic, diastolic = vitals.get("bp_systolic"), vitals.get("bp_diastolic")
    if systolic is not None and diastolic is not None:
        readings.append(("Blood pressure", f"{systolic}/{diastolic} mmHg"))
    elif systolic is not None:
        readings.append(("Systolic", f"{systolic} mmHg"))
    elif diastolic is not None:
        readings.append(("Diastolic", f"{diastolic} mmHg"))
    readings.extend((name, f"{vitals[key]}{unit}") for key, name, unit in (
        ("pulse", "Pulse", " bpm"), ("spo2", "SpO2", "%"), ("temperature", "Temperature", " °C"),
        ("respiratory_rate", "Resp. rate", "/min"), ("weight", "Weight", " kg"),
        ("height", "Height", " cm"), ("bmi", "BMI", ""),
    ) if vitals.get(key) is not None)
    diagnosis = clinical.get("diagnosis")
    codes = ", ".join(clinical.get("icd10_codes") or [])
    if diagnosis or codes or readings:
        content.append(para("Clinical details", heading))
    if diagnosis:
        content.extend([para("Diagnosis", label), para(diagnosis, bold)])
    if codes:
        content.append(para(f"ICD-10  {codes}", body))
    if readings:
        columns = min(len(readings), 3 if compact else 4)
        cells = [[para(name, label), Spacer(1, 2), para(value, bold)] for name, value in readings]
        rows_of_vitals = [cells[i:i + columns] for i in range(0, len(cells), columns)]
        rows_of_vitals[-1].extend([""] * (columns - len(rows_of_vitals[-1])))
        content.extend([Spacer(1, 6), para("Vitals", label), Spacer(1, 3),
                        Table(rows_of_vitals, colWidths=[content_width / columns] * columns, style=TableStyle([
                            ("BACKGROUND", (0, 0), (-1, -1), light),
                            ("INNERGRID", (0, 0), (-1, -1), 0.5, line),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 6),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                            ("LEFTPADDING", (0, 0), (-1, -1), 8),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                        ]))])

    content.append(Spacer(1, 8 if compact else 12))
    rows = [[para("Medicines", bold), "", "", "", ""], [para(column, label) for column in (
        "Medicine", "Dosage / Route", "Frequency / Timing", "Duration\nQty", "Instructions",
    )]]
    for item in items:
        duration = f"{item.duration_days} day" + ("" if item.duration_days == 1 else "s")
        rows.append([para(item.drug_name, bold), para(f"{item.dosage}\n{item.route}"),
                     para("\n".join((item.frequency, *item.meal_timing))), para(f"{duration}\nQty {item.quantity}"),
                     para(item.instructions or "-")])
    cell_padding = 4 if compact else 6
    content.append(_MedicineTable(
        rows, colWidths=[content_width * frac for frac in (.235, .16, .225, .13, .25)],
        hAlign="LEFT", repeatRows=2, splitInRow=1, style=TableStyle([
            ("SPAN", (0, 0), (-1, 0)),
            ("LEFTPADDING", (0, 0), (-1, 0), 0),
            ("BACKGROUND", (0, 1), (-1, 1), light),
            ("ROWBACKGROUNDS", (0, 2), (-1, -1), [colors.white, colors.HexColor("#F6F8FA")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 1), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), cell_padding),
            ("BOTTOMPADDING", (0, 0), (-1, -1), cell_padding),
            ("LINEBELOW", (0, 1), (-1, -1), .4, line),
        ]),
    ))
    if notes:
        content.extend([para("Notes", heading), para(notes)])
    if clinical.get("follow_up_date"):
        content.extend([Spacer(1, 7), para(f"Follow-up  {clinical['follow_up_date']}", bold)])

    def page_footer(canvas: Canvas, doc: SimpleDocTemplate) -> None:
        canvas.saveState()
        left = margin + 6
        right = left + content_width
        canvas.setStrokeColor(line)
        canvas.setLineWidth(.45)
        canvas.line(left, 28, right, 28)
        page = f"Page {doc.page}"
        footer = para(display_uhid, label)
        _, height = footer.wrap(content_width - 60, 24)
        footer.drawOn(canvas, left, 24 - height)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(muted)
        canvas.drawRightString(right, 15, page)
        canvas.restoreState()

    document.build(content, onFirstPage=page_footer, onLaterPages=page_footer)
    return buffer.getvalue()
