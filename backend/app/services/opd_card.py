"""Single-sheet stationery for an existing OPD encounter. Never issue a prescription."""
from io import BytesIO
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from reportlab.lib.pagesizes import A4, A5
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.models.clinical import ClinicalNote
from app.models.encounter import Encounter
from app.models.patient import Patient
from app.models.tenant import Hospital
from app.models.user import User
from app.services.letterhead import demographics, header_for


async def consultation_card(db: AsyncSession, eid: str, user: dict, size: str) -> bytes:
    hid = user["hospital_id"]
    role = user["role"]
    if role not in {"HOSPITAL_ADMIN", "FRONT_DESK", "BILLING_CLERK", "DOCTOR"}:
        raise HTTPException(403, "OPD card printing is restricted")
    row = (await db.execute(
        select(Encounter, Patient, Hospital.name, User.full_name)
        .join(Patient, Patient.id == Encounter.patient_id)
        .join(Hospital, Hospital.id == Encounter.hospital_id)
        .join(User, User.id == Encounter.doctor_id)
        .where(Encounter.id == eid, Encounter.hospital_id == hid, Patient.hospital_id == hid,
               User.hospital_id == hid, Hospital.is_deleted.is_(False), Patient.is_deleted.is_(False),
               Encounter.is_deleted.is_(False), Encounter.encounter_type == "OPD",
               Encounter.status.in_(["CHECKED_IN", "IN_PROGRESS", "COMPLETED"]),
               Encounter.check_in_time.is_not(None))
    )).one_or_none()
    if not row or (role == "DOCTOR" and str(row[0].doctor_id) != str(user["user_id"])):
        raise HTTPException(404, "Checked-in OPD visit unavailable")
    visit, patient, hospital, doctor = row
    when = visit.check_in_time.astimezone(ZoneInfo("Asia/Kolkata"))
    vitals = {}
    if role == "DOCTOR":
        vitals = await db.scalar(select(ClinicalNote.vitals).where(
            ClinicalNote.hospital_id == hid, ClinicalNote.encounter_id == eid,
            ClinicalNote.is_deleted.is_(False), ClinicalNote.finalized_at.is_not(None),
            ClinicalNote.vitals.is_not(None),
        ).order_by(ClinicalNote.created_at.desc(), ClinicalNote.id.desc()).limit(1)) or {}
    return await run_in_threadpool(
        draw_card, size, await header_for(db, hid), hospital,
        " ".join(filter(None, [patient.first_name, patient.middle_name, patient.last_name])),
        patient.registration_number, demographics(patient.date_of_birth, patient.gender, when.date()),
        doctor, visit.department, when.strftime("%d %b %Y   %I:%M %p IST"), visit.token_number, vitals,
    )


def draw_card(size, header, hospital, name, uhid, details, doctor, dept, when, token, vitals):
    small = size == "A5"
    width, height = A5 if small else A4
    out = BytesIO()
    c = Canvas(out, pagesize=(width, height))
    c.setTitle("OPD consultation card")
    m = 20 if small else 29
    w = width - 2*m
    y = height - m
    ink, accent, rule = "#152939", "#145675", "#91A7B1"

    def label(x, top, text, font=10, color=ink, bold=False):
        c.setFillColor(color)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", font)
        c.drawString(x, top-font, str(text))

    def line(x, top, end, bottom):
        c.setStrokeColor(rule)
        c.setLineWidth(0.55)
        c.line(x, top, end, bottom)

    def pair(left, right):
        nonlocal y
        n = 1
        for i, (title, value) in enumerate((left, right)):
            x = m + i*w*.56
            label(x, y, title, 8, accent, True)
            font = 10 if small else 12
            available = w*(.43 if i else .55)
            lines = []
            for part in simpleSplit(str(value), "Helvetica-Bold", font, available):
                while stringWidth(part, "Helvetica-Bold", font) > available:
                    cut = len(part) - 1
                    while stringWidth(part[:cut], "Helvetica-Bold", font) > available:
                        cut -= 1
                    lines.append(part[:cut])
                    part = part[cut:]
                lines.append(part)
            n = max(n, len(lines))
            for j, part in enumerate(lines):
                label(x, y-10-j*(font+1), part, font, bold=True)
        y -= 15+n*(font+1)

    if header:
        img = ImageReader(BytesIO(header))
        iw, ih = img.getSize()
        scale = min(w/iw, height*.12/ih)
        y -= ih*scale
        c.drawImage(img, (width-iw*scale)/2, y, iw*scale, ih*scale)
        y -= 8
    else:
        for part in simpleSplit(hospital, "Helvetica-Bold", 16, w):
            label(m, y, part, 16, bold=True)
            y -= 21
    line(m, y, m+w, y)
    label(m, y-4, "OPD CONSULTATION CARD", 12, accent, True)
    label(m+w*.72, y-4, f"Token  #{token}" if token else "OPD", 12, bold=True)
    y -= 25
    pair(("PATIENT", name), ("UHID", uhid))
    pair(("AGE / GENDER", details), ("CHECK-IN", when))
    pair(("DOCTOR", doctor), ("DEPARTMENT", dept))
    line(m, y, m+w, y)
    step = 30 if small else 35
    for i, (title, key) in enumerate([
        ("BP (mmHg)", ""), ("Pulse (bpm)", "pulse"), ("SpO2 (%)", "spo2"), ("RR (/min)", "respiratory_rate"),
        ("Temp (°C)", "temperature"), ("Weight (kg)", "weight"), ("Height (cm)", "height"), ("BMI", "bmi"),
    ]):
        x = m+(i%4)*w/4
        top = y-3-(i//4)*step
        label(x, top, title, 9, accent, True)
        value = vitals.get(key)
        if not key:
            bp = [vitals.get(k) for k in ("bp_systolic", "bp_diastolic")]
            value = "/".join(str(v) if v is not None else "___" for v in bp) if any(bp) else None
        if value is None:
            line(x, top-step+6, x+w/4-12, top-step+6)
        else:
            label(x, top-10, value, 11, bold=True)
    y -= 2*step+5
    line(m, y, m+w, y)
    bottom = m+40
    if y-bottom < 135:
        raise HTTPException(422, "Visit details exceed this sheet. Review details or choose A4.")
    rx = m
    if not small:
        rx += w*.23
        line(rx, y, rx, bottom)
        for i, title in enumerate(("Allergies", "History", "Findings")):
            label(m, y-10-i*(y-bottom)/3, title, 10, accent, True)
        rx += 12
    label(rx, y-7, "Rx", 17, accent, True)
    line(m, bottom, m+w, bottom)
    label(m, bottom-8, "Follow-up  __________________", 9)
    label(m+w*.58, bottom-8, "Doctor's signature & stamp", 9)
    label(m, bottom-27, "For handwriting only. Valid only when completed and signed by the doctor.", 8, accent)
    c.save()
    return out.getvalue()
