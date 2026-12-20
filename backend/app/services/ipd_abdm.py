"""Discharge document adapter for verified ABDM consent and the existing HIP transport."""

import json
from datetime import UTC, datetime
from html import escape
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm.client import ABDMError
from app.core.tenant_context import current_hospital
from app.models.abdm import ABDMCareContextLink, ABDMConsentArtefact
from app.models.patient import Patient
from app.utils.fhir import (
    build_discharge_summary_bundle,
    build_encounter_resource,
    build_organization_resource,
    build_patient_resource,
    build_practitioner_resource,
)


async def discharge_reference(db: AsyncSession, hid: str, aid: UUID) -> tuple[Patient, str]:
    record = (
        await db.execute(
            select(Patient)
            .join_from(Patient, Patient.admissions)
            .where(Patient.hospital_id == hid, Patient.is_deleted.is_(False))
            .where(text("admissions.id=CAST(:aid AS uuid) AND admissions.status='DISCHARGED'")),
            {"aid": str(aid)},
        )
    ).scalar_one_or_none()
    if record is None:
        raise HTTPException(404, "Completed inpatient discharge not found")
    discharge_id = await db.scalar(
        text("""
        SELECT id FROM public.ipd_discharges WHERE hospital_id=:hid AND admission_id=:aid
    """),
        {"hid": hid, "aid": aid},
    )
    if discharge_id is None:
        raise HTTPException(404, "Completed inpatient discharge not found")
    if not record.abha_address or record.abha_kyc_status != "VERIFIED":
        raise HTTPException(409, "Linking requires a verified ABHA identity")
    return record, f"IPD-{discharge_id}"


async def discharge_bundle(
    db: AsyncSession, reference: str, consent_id: str, *, requested_window: tuple[datetime, datetime] | None = None,
) -> dict:
    from app.core.encryption import decrypt_field

    denial = ABDMError("Discharge record is outside the verified consent", "ABDM-IPD-403", 403)
    try:
        record_id = UUID(reference.removeprefix("IPD-"))
    except ValueError as exc:
        raise denial from exc
    scope = (
        (
            await db.execute(
                text("""
        SELECT d.hospital_id,d.summary_payload,d.discharged_at,a.admission_date,a.encounter_id,a.patient_id,
               u.id AS doctor_id,u.full_name,u.registration_number,h.name AS hospital_name,h.hfr_facility_id
        FROM public.ipd_discharges d JOIN public.admissions a ON (a.hospital_id,a.id)=(d.hospital_id,d.admission_id)
        JOIN public.users u ON (u.hospital_id,u.id)=(d.hospital_id,d.finalized_by)
        JOIN public.hospitals h ON h.id=d.hospital_id
        WHERE d.id=:id AND d.hospital_id=public.hms_current_hospital_id()
          AND a.status='DISCHARGED' AND NOT a.is_deleted AND h.is_active AND NOT h.is_deleted
    """),
                {"id": record_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    hospital = current_hospital.get()
    if (not scope or not hospital or str(hospital["hospital_id"]) != str(scope["hospital_id"])
            or not hospital.get("hip_id") or hospital.get("abdm_env") not in ("SANDBOX", "PRODUCTION")
            or not scope["hfr_facility_id"] or not scope["registration_number"]):
        raise denial
    consent = await db.scalar(
        select(ABDMConsentArtefact).where(
            ABDMConsentArtefact.hospital_id == scope["hospital_id"],
            ABDMConsentArtefact.consent_id == consent_id,
            ABDMConsentArtefact.role == "HIP",
            ABDMConsentArtefact.status == "GRANTED",
            ABDMConsentArtefact.signature_verified.is_(True),
            ABDMConsentArtefact.is_deleted.is_(False),
        )
    )
    if (
        not consent
        or "DischargeSummary" not in consent.hi_types
        or not consent.date_from <= scope["discharged_at"] <= consent.date_to
        or (requested_window is not None and not requested_window[0] <= scope["discharged_at"] <= requested_window[1])
        or consent.data_erase_at <= datetime.now(UTC)
        or not any(
            isinstance(ctx, dict)
            and ctx.get("patientReference", str(scope["patient_id"])) == str(scope["patient_id"])
            and (ctx.get("careContextReference") or ctx.get("referenceNumber")) == reference
            for ctx in consent.care_contexts
        )
    ):
        raise denial
    patient = await db.scalar(
        select(Patient).where(
            Patient.hospital_id == scope["hospital_id"],
            Patient.id == scope["patient_id"],
            Patient.is_deleted.is_(False),
        )
    )
    if (
        not patient
        or patient.abha_kyc_status != "VERIFIED" or not patient.abha_verified_at
        or not patient.abha_address
        or patient.abha_address != consent.patient_abha
    ):
        raise denial
    linked = await db.scalar(
        select(ABDMCareContextLink.id)
        .where(
            ABDMCareContextLink.hospital_id == scope["hospital_id"],
            ABDMCareContextLink.patient_id == patient.id,
            ABDMCareContextLink.abha_address == patient.abha_address,
            ABDMCareContextLink.care_context_ref == reference,
            ABDMCareContextLink.link_request_mode == hospital.get("abdm_env"),
            ABDMCareContextLink.link_request_hip_id == hospital.get("hip_id"),
            ABDMCareContextLink.status == "LINKED",
            ABDMCareContextLink.is_deleted.is_(False),
        )
        .limit(1)
    )
    if not linked:
        raise denial
    document = json.loads(decrypt_field(scope["summary_payload"]))
    narrative = "".join(
        "<p><b>" + escape(title) + "</b> " + escape(body) + "</p>"
        for title, body in document["sections"].items()
    )
    bundle = build_discharge_summary_bundle(
        patient=build_patient_resource(
            str(patient.id),
            f"{patient.first_name} {patient.last_name}",
            patient.gender.value,
            patient.date_of_birth.isoformat(),
            abha_id=patient.abha_id, uhid=patient.registration_number, hospital_id=str(patient.hospital_id),
        ),
        practitioner=build_practitioner_resource(
            str(scope["doctor_id"]), scope["full_name"], scope["registration_number"]
        ),
        organization=build_organization_resource(
            str(scope["hospital_id"]), scope["hospital_name"], scope["hfr_facility_id"]
        ),
        encounter=build_encounter_resource(
            str(scope["encounter_id"]),
            str(patient.id),
            str(scope["doctor_id"]),
            "COMPLETED",
            "IPD",
            scope["admission_date"].isoformat(),
            scope["discharged_at"].isoformat(),
        ),
        summary_text=narrative,
    )
    bundle["entry"][0]["resource"]["date"] = scope["discharged_at"].isoformat()
    return bundle


def ipd_references(contexts: list[dict[str, Any]]) -> set[str]:
    return {
        value
        for context in contexts
        if isinstance(context, dict)
        and isinstance(
            value := context.get("careContextReference") or context.get("referenceNumber"), str
        )
        and value.startswith("IPD-")
    }
