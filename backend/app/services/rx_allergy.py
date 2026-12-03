"""Checks recorded allergy text against the medicines in a tenant's encounter."""

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable
from typing import Protocol

from fastapi import HTTPException
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.encounter import Encounter
from app.models.patient import Patient
from app.models.pharmacy import Drug
from app.schemas.clinical import AllergyReview, AllergyWarning

TENANT = text("public.hms_current_hospital_id()")


class SelectedMedicine(Protocol):
    @property
    def drug_id(self) -> str | None: ...
    @property
    def drug_name(self) -> str: ...


async def catalog_drugs(db: AsyncSession, selections: Iterable[SelectedMedicine]) -> dict[str, Drug]:
    identifiers = {item.drug_id for item in selections if item.drug_id}
    if not identifiers:
        return {}
    results = await db.scalars(select(Drug).where(
        Drug.id.in_(identifiers), or_(Drug.hospital_id.is_(None), Drug.hospital_id == TENANT),
        Drug.is_active.is_(True), Drug.is_deleted.is_(False), Drug.cdci_type != "SUBSTANCE",
    ))
    products = {drug.id: drug for drug in results}
    if identifiers != products.keys():
        raise HTTPException(404, "A selected medication is unavailable")
    return products


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


async def check(
    db: AsyncSession, encounter_id: str, selections: Iterable[SelectedMedicine],
    products: dict[str, Drug] | None = None,
) -> AllergyReview:
    patient = (await db.execute(select(Patient.allergies).join(
        Encounter, (Encounter.patient_id == Patient.id) & (Encounter.hospital_id == Patient.hospital_id),
    ).where(Encounter.id == encounter_id, Encounter.hospital_id == TENANT,
            Encounter.is_deleted.is_(False), Patient.is_deleted.is_(False)))).one_or_none()
    if patient is None:
        raise HTTPException(404, "Encounter not found")
    if products is None:
        products = await catalog_drugs(db, selections)
    if not patient.allergies or not isinstance(patient.allergies, list):
        return AllergyReview()
    findings = []
    for item in selections:
        drug = products.get(item.drug_id) if item.drug_id else None
        name = drug.name if drug else item.drug_name
        labels = (drug.substance_name, drug.generic_name, drug.name) if drug else (name,)
        medicine_text = normalized(" ".join(label for label in labels if label))
        for allergy in patient.allergies:
            if not isinstance(allergy, str) or len(normalized(allergy)) < 2:
                continue
            term = normalized(allergy)
            if not re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", medicine_text):
                continue
            match = AllergyWarning(drug_id=item.drug_id, drug_name=name, recorded_allergy=allergy)
            if match not in findings:
                findings.append(match)
    if not findings:
        return AllergyReview()
    serialized = sorted(json.dumps(warning.model_dump(), sort_keys=True) for warning in findings)
    stamp = hashlib.sha256(json.dumps([encounter_id, serialized]).encode()).hexdigest()
    return AllergyReview(warnings=findings, allergy_review=stamp)
