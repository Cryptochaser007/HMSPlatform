"""Tenant-scoped registration, search, photos, and patient consent."""

from datetime import UTC, datetime
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from httpx import HTTPError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm.availability import require_abdm_enabled
from app.core.audit import AuditAction, get_audit_logger
from app.core.cloud_adapters import get_storage_provider
from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import PaginationParams, get_pagination
from app.core.rbac import Permission
from app.core.security import get_current_user, require_permissions
from app.models.consent import Consent, ConsentStatus, ConsentType
from app.schemas.consent import ConsentCreate, ConsentResponse
from app.schemas.patient import (
    PatientCreate,
    PatientListResponse,
    PatientPhoto,
    PatientResponse,
    PatientSearchParams,
    PatientShareLookup,
    PatientSummary,
    PatientUpdate,
)
from app.services import patient_registration_share as share
from app.services.patient_photos import MAX_PHOTO_BYTES, PHOTO_EXPIRY, clean_photo
from app.services.patient_service import patient_service


class PatientRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def without_private_input(request: Request):
            try:
                return await handle(request)
            except RequestValidationError as exc:
                raise HTTPException(422, [
                    {key: item[key] for key in ("loc", "msg", "type")} for item in exc.errors()
                ]) from None

        return without_private_input


router = APIRouter(prefix="/patients", tags=["Patient Registration & Demographics"], route_class=PatientRoute)
can_read = Depends(require_permissions(Permission.PATIENT_READ.value))
can_create = Depends(require_permissions(Permission.PATIENT_CREATE.value))
can_update = Depends(require_permissions(Permission.PATIENT_UPDATE.value))
storage_errors = (BotoCoreError, ClientError, HTTPError, RuntimeError, ValueError)


def patient_response(patient, schema):
    result = schema.model_validate(patient)
    result.membership_discount_percent = patient.effective_discount
    if result.membership_scheme in {"Senior Citizen (10%)", "Staff (25%)"} and not patient.effective_discount:
        result.membership_scheme = "General (0%)"
        result.membership_review_required = True
    if not get_settings().ABDM_ENABLED:
        result.abha_id = result.abha_address = result.abha_verified_at = None
        result.abha_kyc_status = "UNVERIFIED"
    return result


@router.post("/", response_model=PatientResponse, status_code=201, dependencies=[can_create])
async def register_patient(
    data: PatientCreate, user=Depends(get_current_user), db=Depends(get_db),
) -> PatientResponse:
    patient = await share.register_with_consent(db, data, user)
    return patient_response(patient, PatientResponse)


async def search_registry(db, params, pagination) -> PatientListResponse:
    res = await patient_service.search_patients(db, params, page=pagination.page, page_size=pagination.page_size)
    return PatientListResponse(
        items=[patient_response(patient, PatientSummary) for patient in res["items"]],
        total=res["total"], page=res["page"], page_size=res["page_size"],
    )


@router.get("/", response_model=PatientListResponse, dependencies=[can_read])
async def list_patients(
    query: str | None = Query(None, max_length=150),
    search: str | None = Query(None, max_length=150, include_in_schema=False),
    pagination: PaginationParams = Depends(get_pagination), db=Depends(get_db),
) -> PatientListResponse:
    return await search_registry(db, PatientSearchParams.model_validate({"query": query or search}), pagination)


@router.post("/search", response_model=PatientListResponse, dependencies=[can_read])
async def search_patients(
    data: PatientSearchParams, pagination: PaginationParams = Depends(get_pagination), db=Depends(get_db),
) -> PatientListResponse:
    # Keep patient identifiers in the request body for the live registry search.
    return await search_registry(db, data, pagination)


@router.get("/registration-shares", dependencies=[can_create, Depends(require_abdm_enabled)])
async def registration_shares(user=Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    return await share.recent_profiles(db, user["hospital_id"])


@router.post("/registration-shares/lookup", dependencies=[can_create, Depends(require_abdm_enabled)])
async def registration_share_lookup(data: PatientShareLookup, user=Depends(get_current_user), db=Depends(get_db)):
    profile = await share.find_profile(db, user["hospital_id"], data.share_id, data.abha_address)
    return await share.read_autofill(profile, user["hospital_id"])


@router.get("/{patient_id}", response_model=PatientSummary, dependencies=[can_read])
async def get_patient_by_id(patient_id: UUID, db=Depends(get_db)) -> PatientSummary:
    return patient_response(await patient_service.get_patient(db, str(patient_id), summary=True), PatientSummary)


@router.get("/{patient_id}/registration", response_model=PatientResponse, dependencies=[can_update])
async def patient_registration_details(patient_id: UUID, db=Depends(get_db)) -> PatientResponse:
    return patient_response(await patient_service.get_patient(db, str(patient_id)), PatientResponse)


@router.put("/{patient_id}", response_model=PatientResponse, dependencies=[can_update])
async def update_patient(patient_id: UUID, data: PatientUpdate, user=Depends(get_current_user), db=Depends(get_db)):
    if data.model_fields_set & {"abha_id", "abha_address"}:
        require_abdm_enabled()
        raise HTTPException(409, "Use the authenticated ABHA verification workflow to link an identity")
    patient = await patient_service.update_patient(db, str(patient_id), data, user)
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="Patient", entity_id=patient.id,
        new_value={"fields_updated": sorted(data.model_fields_set)},
    )
    return patient_response(patient, PatientResponse)


@router.post("/{patient_id}/photo", response_model=PatientPhoto, dependencies=[can_update])
async def upload_photo(patient_id: UUID, file: UploadFile, user=Depends(get_current_user), db=Depends(get_db)):
    patient = await patient_service.get_patient(db, str(patient_id), lock=True)
    try:
        photo = await run_in_threadpool(clean_photo, await file.read(MAX_PHOTO_BYTES + 1))
    finally:
        await file.close()
    key = f"{patient.hospital_id}/patients/{patient.id}/portrait.jpg"
    try:
        storage = get_storage_provider()
        await storage.ensure_private()
        await storage.put_object(key, photo, "image/jpeg", overwrite=True)
        url = await storage.signed_url(key, PHOTO_EXPIRY, content_type="image/jpeg")
    except storage_errors:
        raise HTTPException(503, "Private photo storage is unavailable") from None
    patient.photo_object_key = key
    patient.photo_url = None
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="PatientPhoto",
        entity_id=patient.id, new_value={"format": "jpeg"},
    )
    return PatientPhoto(url=url, expires_in=PHOTO_EXPIRY)


@router.get("/{patient_id}/photo", response_model=PatientPhoto, dependencies=[can_read])
async def get_photo(patient_id: UUID, db=Depends(get_db)) -> PatientPhoto:
    patient = await patient_service.get_patient(db, str(patient_id))
    if not patient.photo_object_key:
        raise HTTPException(404, "No photo on file")
    try:
        storage = get_storage_provider()
        await storage.ensure_private()
        url = await storage.signed_url(patient.photo_object_key, PHOTO_EXPIRY, content_type="image/jpeg")
    except storage_errors:
        raise HTTPException(503, "Private photo storage is unavailable") from None
    return PatientPhoto(url=url, expires_in=PHOTO_EXPIRY)


@router.delete("/{patient_id}", dependencies=[Depends(require_permissions(Permission.PATIENT_DELETE.value))])
async def delete_patient_dpdp(patient_id: UUID, user=Depends(get_current_user), db=Depends(get_db)) -> dict[str, str]:
    patient = await patient_service.get_patient(db, str(patient_id), lock=True)
    if patient.photo_object_key:
        try:
            await get_storage_provider().delete_object(patient.photo_object_key)
        except storage_errors:
            raise HTTPException(503, "Patient photo could not be removed") from None
    await patient_service.soft_delete_patient(db, patient)
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.DELETE, entity_type="Patient", entity_id=patient.id,
        new_value={"reason": "Patient erasure request"},
    )
    return {"message": "Patient record anonymized and removed from the registry"}


@router.post(
    "/{patient_id}/consents", response_model=ConsentResponse,
    dependencies=[Depends(require_permissions(Permission.CONSENT_MANAGE.value))],
)
async def record_patient_consent(patient_id: UUID, data: ConsentCreate, user=Depends(get_current_user), db=Depends(get_db)):
    patient = await patient_service.get_patient(db, str(patient_id), summary=True)
    consent = Consent(
        patient_id=patient.id, consent_type=ConsentType(data.consent_type), purpose=data.purpose,
        data_categories=data.data_categories or ["demographics", "clinical"],
        granted_to=data.granted_to, status=ConsentStatus.GRANTED, granted_at=datetime.now(UTC),
        expires_at=data.expires_at,
    )
    db.add(consent)
    await db.flush()
    await db.refresh(consent)
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.CONSENT_GRANTED, entity_type="Consent",
        entity_id=str(consent.id), new_value={"consent_type": data.consent_type, "patient_id": patient.id},
    )
    return ConsentResponse.model_validate(consent)


@router.get(
    "/{patient_id}/consents", response_model=list[ConsentResponse],
    dependencies=[Depends(require_permissions(Permission.CONSENT_READ.value))],
)
async def list_patient_consents(patient_id: UUID, db: AsyncSession = Depends(get_db)) -> list[ConsentResponse]:
    patient = await patient_service.get_patient(db, str(patient_id), summary=True)
    result = await db.scalars(select(Consent).where(
        Consent.patient_id == patient.id, Consent.is_deleted.is_(False)
    ))
    return [ConsentResponse.model_validate(row) for row in result]
