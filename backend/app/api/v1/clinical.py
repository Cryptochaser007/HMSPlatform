"""Electronic Medical Records (EMR): SOAP notes, vitals, prescriptions."""

from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.patients import PatientRoute
from app.api.v1.triage import router as triage_router
from app.core.audit import AuditAction, get_audit_logger
from app.core.database import get_db
from app.core.rbac import Permission
from app.core.security import get_current_user, require_permissions
from app.schemas.clinical import (
    AllergyCheck,
    AllergyReview,
    ClinicalNoteCreate,
    ClinicalNoteResponse,
    ClinicalNoteUpdate,
    ConsultationComplete,
    ConsultationContext,
    ConsultationHistory,
    ConsultationResult,
    PrescriptionCreate,
    PrescriptionResponse,
    PrescriptionSign,
)
from app.schemas.rx_catalog import ICD10, DiagnosisSuggestion, TemplateSave
from app.services import rx_allergy, rx_catalog_service
from app.services.clinical_service import clinical_service, whatsapp_number
from app.services.encounter_service import encounter_service
from app.services.prescription_pdf import PageSize, render_prescription

router = APIRouter(prefix="/clinical", tags=["Electronic Medical Records (EMR)"], route_class=PatientRoute)
emr_read = Depends(require_permissions(Permission.ENCOUNTER_READ.value, Permission.EMR_READ.value))
router.include_router(triage_router)


@router.get("/encounters/{encounter_id}/context", response_model=ConsultationContext, dependencies=[emr_read])
async def consultation_context(
    encounter_id: UUID, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> ConsultationContext:
    encounter = await encounter_service.get_encounter(db, str(encounter_id))
    return await clinical_service.consultation_context(db, encounter, user)


@router.get("/encounters/{encounter_id}/history", response_model=ConsultationHistory, dependencies=[emr_read])
async def consultation_history(
    encounter_id: UUID, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> ConsultationHistory:
    encounter = await encounter_service.get_encounter(db, str(encounter_id))
    return await clinical_service.consultation_history(db, encounter, user)


@router.post("/encounters/{encounter_id}/complete", response_model=ConsultationResult,
             dependencies=[Depends(require_permissions(Permission.EMR_CREATE.value, Permission.ENCOUNTER_UPDATE.value))])
async def finalize_consultation(
    encounter_id: UUID, data: ConsultationComplete,
    user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> ConsultationResult:
    return await clinical_service.finalize_consultation(db, str(encounter_id), data, user)


@router.get("/encounters/{encounter_id}/whatsapp-link", dependencies=[emr_read])
async def consultation_whatsapp_link(
    encounter_id: UUID, response: Response,
    user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    encounter = await encounter_service.get_encounter(db, str(encounter_id))
    clinical_service.check_consultation_access(encounter, user)
    if encounter.status != "COMPLETED":
        raise HTTPException(409, "Complete the consultation before opening WhatsApp")
    patient = await clinical_service.consultation_patient(db, encounter)
    number = whatsapp_number(patient)
    if not number:
        raise HTTPException(404, "The patient has no eligible WhatsApp opt-in")
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.EXPORT, entity_type="ConsultationContact",
        entity_id=encounter.id, new_value={"channel": "WHATSAPP"},
    )
    response.headers["Cache-Control"] = "private, no-store"
    query = urlencode({"text": "Hello, please contact the hospital for your visit documents."})
    return {"url": f"https://wa.me/{number}?{query}"}


@router.get("/diagnosis-suggestions", response_model=list[DiagnosisSuggestion],
            dependencies=[Depends(require_permissions(Permission.EMR_READ.value, Permission.DRUG_INVENTORY_READ.value))])
async def diagnosis_suggestions(
    icd10_code: ICD10 | None = None,
    q: str | None = Query(None, min_length=2, max_length=100),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    if not icd10_code and (q is None or len(q.strip()) < 2):
        raise HTTPException(422, "Enter an ICD-10 code or diagnosis name")
    return await rx_catalog_service.suggestions(
        db, current_user["hospital_id"], current_user["user_id"], icd10_code, q,
    )


@router.post("/diagnosis-suggestions", status_code=201,
             dependencies=[Depends(require_permissions(Permission.EMR_READ.value, Permission.DRUG_INVENTORY_READ.value))])
async def save_diagnosis_template(
    data: TemplateSave, current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await rx_catalog_service.save_template(
        db, current_user["hospital_id"], current_user["user_id"], current_user["role"], data,
    )


@router.post(
    "/notes",
    response_model=ClinicalNoteResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permissions(Permission.EMR_CREATE.value))],
)
async def create_clinical_note(
    data: ClinicalNoteCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClinicalNoteResponse:
    """Record clinical consultation note (SOAP, progress note, or procedure)."""
    note = await clinical_service.create_clinical_note(
        db, data, author_id=current_user["user_id"]
    )

    logger = await get_audit_logger()
    await logger.log(
        db,
        user_id=current_user["user_id"],
        action=AuditAction.CREATE,
        entity_type="ClinicalNote",
        entity_id=str(note.id),
        new_value={"type": note.note_type, "encounter_id": note.encounter_id},
    )
    return ClinicalNoteResponse.model_validate(note)


@router.get(
    "/notes/{encounter_id}",
    response_model=list[ClinicalNoteResponse],
    dependencies=[Depends(require_permissions(Permission.EMR_READ.value))],
)
async def get_encounter_notes(
    encounter_id: str,
    db: AsyncSession = Depends(get_db),
) -> list[ClinicalNoteResponse]:
    """Retrieve all clinical notes and history recorded under an encounter."""
    notes = await clinical_service.get_notes_for_encounter(db, encounter_id)
    return [ClinicalNoteResponse.model_validate(n) for n in notes]


@router.put(
    "/notes/{note_id}/amend",
    response_model=ClinicalNoteResponse,
    dependencies=[Depends(require_permissions(Permission.EMR_UPDATE.value))],
)
async def amend_clinical_note(
    note_id: str,
    data: ClinicalNoteUpdate,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ClinicalNoteResponse:
    """Create an amendment note linked to original (enforces immutable medical records)."""
    amendment = await clinical_service.amend_note(
        db, note_id, data, author_id=current_user["user_id"]
    )

    logger = await get_audit_logger()
    await logger.log(
        db,
        user_id=current_user["user_id"],
        action=AuditAction.UPDATE,
        entity_type="ClinicalNote",
        entity_id=str(amendment.id),
        new_value={"amended_from_id": note_id},
    )
    return ClinicalNoteResponse.model_validate(amendment)


@router.post(
    "/prescriptions",
    response_model=PrescriptionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_CREATE.value))],
)
async def create_prescription(
    data: PrescriptionCreate,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PrescriptionResponse:
    """Create a digital prescription with medication dosages and schedules."""
    prescription, review = await clinical_service.create_prescription(
        db, data, doctor_id=current_user["user_id"]
    )

    logger = await get_audit_logger()
    await logger.log(
        db,
        user_id=current_user["user_id"],
        action=AuditAction.CREATE,
        entity_type="Prescription",
        entity_id=str(prescription.id),
        new_value={"item_count": len(prescription.items)},
    )
    return PrescriptionResponse.model_validate(prescription).model_copy(
        update={"warnings": review.warnings, "overlaps": review.overlaps, "allergy_review": review.allergy_review},
    )


@router.post("/prescriptions/check-allergies", response_model=AllergyReview,
             dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_CREATE.value))])
async def check_prescription_allergies(data: AllergyCheck, db: AsyncSession = Depends(get_db)) -> AllergyReview:
    return await rx_allergy.check(db, str(data.encounter_id), data.items)


@router.get("/patients/{patient_id}/last-prescription", response_model=PrescriptionResponse,
            dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_READ.value))])
async def last_prescription(patient_id: UUID, db: AsyncSession = Depends(get_db)) -> PrescriptionResponse:
    return PrescriptionResponse.model_validate(await clinical_service.last_signed_prescription(db, str(patient_id)))


@router.get("/prescriptions/{prescription_id}/pdf", response_class=Response,
            dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_READ.value))])
async def print_prescription(
    prescription_id: UUID, page_size: PageSize = "A4",
    current_user: dict[str, Any] = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Response:
    pdf = await render_prescription(db, str(prescription_id), page_size)
    logger = await get_audit_logger()
    await logger.log(db, user_id=current_user["user_id"], action=AuditAction.PRINT,
                     entity_type="Prescription", entity_id=str(prescription_id))
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="prescription-{prescription_id}.pdf"',
        "Cache-Control": "private, no-store",
    })


@router.get(
    "/prescriptions/{encounter_id}",
    response_model=list[PrescriptionResponse],
    dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_READ.value))],
)
async def get_encounter_prescriptions(
    encounter_id: str,
    db: AsyncSession = Depends(get_db),
) -> list[PrescriptionResponse]:
    """Get all prescriptions issued during an encounter."""
    prescriptions = await clinical_service.get_prescriptions_for_encounter(db, encounter_id)
    return [PrescriptionResponse.model_validate(p) for p in prescriptions]


@router.put(
    "/prescriptions/{prescription_id}/sign",
    response_model=PrescriptionResponse,
    dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_CREATE.value))],
)
async def sign_prescription(
    prescription_id: UUID,
    data: PrescriptionSign | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PrescriptionResponse:
    """Doctor digitally signs the prescription to authorize pharmacy dispensing."""
    prescription, review = await clinical_service.sign_prescription(
        db, str(prescription_id), doctor_id=current_user["user_id"],
        allergy_review=data.allergy_review if data else None,
        overlap_reason=data.overlap_reason if data else None,
    )

    logger = await get_audit_logger()
    await logger.log(
        db,
        user_id=current_user["user_id"],
        action=AuditAction.UPDATE,
        entity_type="Prescription",
        entity_id=str(prescription_id),
        new_value={"status": "SIGNED", "allergy_warning_count": len(review.warnings)},
    )
    return PrescriptionResponse.model_validate(prescription).model_copy(
        update={"warnings": review.warnings, "overlaps": review.overlaps, "allergy_review": review.allergy_review},
    )


@router.get(
    "/patient/{patient_id}/timeline",
    dependencies=[Depends(require_permissions(Permission.EMR_READ.value))],
)
async def get_patient_clinical_timeline(
    patient_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Retrieve unified historical clinical timeline for the patient."""
    timeline = await clinical_service.get_patient_history(db, patient_id)
    return {
        "encounter_count": len(timeline["encounters"]),
        "note_count": len(timeline["clinical_notes"]),
        "prescription_count": len(timeline["prescriptions"]),
    }

