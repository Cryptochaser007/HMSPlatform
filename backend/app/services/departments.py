"""Shared clinical department names used by registration, the roster and OPD routing."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Department
from app.models.user import User

OUTPATIENT = "Outpatient Department (OPD)"
GENERAL_MEDICINE = "General Medicine (Internal Medicine)"
CARDIOLOGY = "Cardiology & Cardiothoracic/Vascular Surgery (CTVS)"

CATALOG = {
    "Core & General Clinical Departments": [
        "Emergency Medicine / Casualty", OUTPATIENT, "Inpatient Department (IPD) / Wards",
        GENERAL_MEDICINE, "General Surgery", "Critical Care / Intensive Care Units (ICU, MICU, SICU, ICCU)",
        "Anaesthesiology & Pain Management",
    ],
    "Medical & Surgical Specialties": [
        CARDIOLOGY, "Neurology & Neurosurgery", "Orthopaedics & Spine Surgery", "Obstetrics & Gynaecology",
        "Paediatrics, Neonatology & Paediatric Surgery", "Oncology (Medical, Surgical & Radiation)",
        "Gastroenterology & Hepatobiliary Surgery", "Nephrology & Urology", "Pulmonology / Respiratory Medicine",
        "Endocrinology & Diabetology", "Dermatology", "ENT (Otorhinolaryngology)", "Ophthalmology",
        "Dentistry & Maxillofacial Surgery", "Psychiatry & Clinical Psychology",
        "Rheumatology, Geriatrics & Physical Medicine and Rehabilitation (PMR)",
    ],
    "Diagnostic & Supportive Departments": [
        "Radiology & Interventional Radiology", "Nuclear Medicine", "Pathology & Laboratory Medicine",
        "Blood Centre / Transfusion Medicine", "Pharmacy & CSSD", "Nutrition & Dietetics / Physiotherapy",
    ],
}
NAMES = tuple(name for group in CATALOG.values() for name in group)
ALIASES = {name.casefold(): name for name in NAMES}
ALIASES.update({
    "opd": OUTPATIENT, "general medicine": GENERAL_MEDICINE, "internal medicine": GENERAL_MEDICINE,
    "cardiology": CARDIOLOGY, "orthopedics": "Orthopaedics & Spine Surgery",
    "pediatrics": "Paediatrics, Neonatology & Paediatric Surgery", "gynecology": "Obstetrics & Gynaecology",
})


def canonical(name: str | None) -> str | None:
    return ALIASES.get((name or "").strip().casefold())


async def hospital_specialties(db: AsyncSession, hospital_id: str) -> list[str]:
    names = set((await db.scalars(select(Department.name).where(
        Department.hospital_id == hospital_id, Department.is_deleted.is_(False)
    ))).all())
    selected = {canonical(name) for name in names}
    # Original installations only had an OPD row (or no department rows).
    if names <= {"OPD"}:
        existing = await db.scalars(select(User.department).distinct().where(
            User.hospital_id == hospital_id, User.role == "DOCTOR", User.is_deleted.is_(False)))
        selected.update(canonical(name) for name in existing)
        selected.add(GENERAL_MEDICINE)
    return [name for name in NAMES if name != OUTPATIENT and name in selected]


async def doctor_department(db: AsyncSession, hospital_id: str, name: str | None) -> str:
    selected = canonical(name)
    if not selected or selected not in await hospital_specialties(db, hospital_id):
        raise HTTPException(422, "Choose a doctor department offered by this hospital.")
    return selected
