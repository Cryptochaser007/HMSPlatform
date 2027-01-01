"""Atomic self-service trial hospital onboarding."""
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field, SecretStr, StrictBool
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.database import get_db
from app.core.dependencies import RateLimiter
from app.core.password_policy import validate_new_password
from app.core.security import get_current_user, hash_password
from app.models.tenant import Department, Hospital
from app.models.user import User
from app.services import letterhead
from app.services.departments import (
    CATALOG,
    GENERAL_MEDICINE,
    NAMES,
    OUTPATIENT,
    hospital_specialties,
)

router = APIRouter(prefix="/tenants", tags=["Hospital onboarding"])


class HospitalSignup(BaseModel):
    departments: list[str] = Field(default_factory=lambda: [GENERAL_MEDICINE], min_length=1, max_length=len(NAMES))
    hospital_name: str = Field(min_length=2, max_length=255)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    admin_name: str = Field(min_length=2, max_length=255)
    admin_email: EmailStr
    admin_password: SecretStr = Field(repr=False)
    has_inhouse_pharmacy: StrictBool = False


class PharmacySettings(BaseModel):
    has_inhouse_pharmacy: StrictBool


@router.get("/settings", response_model=PharmacySettings)
async def get_settings(user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> PharmacySettings:
    enabled = await db.scalar(text("SELECT has_inhouse_pharmacy FROM public.hospitals WHERE id=:hospital"),
                              {"hospital": user["hospital_id"]})
    if enabled is None:
        raise HTTPException(404, "Hospital not found")
    return PharmacySettings(has_inhouse_pharmacy=enabled)


@router.patch("/settings", response_model=PharmacySettings)
async def set_settings(
    data: PharmacySettings, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> PharmacySettings:
    if user["role"] != "HOSPITAL_ADMIN":
        raise HTTPException(403, "Only hospital administrators can change pharmacy mode")
    enabled = await db.scalar(text("""
        UPDATE public.hospitals SET has_inhouse_pharmacy=:enabled WHERE id=:hospital AND NOT is_deleted
        RETURNING has_inhouse_pharmacy
    """), {"enabled": data.has_inhouse_pharmacy, "hospital": user["hospital_id"]})
    if enabled is None:
        raise HTTPException(404, "Hospital not found")
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="HospitalPharmacySettings",
        entity_id=user["hospital_id"], new_value={"has_inhouse_pharmacy": enabled},
    )
    return PharmacySettings(has_inhouse_pharmacy=enabled)


@router.get("/department-catalog")
async def department_catalog() -> dict:
    return CATALOG


@router.get("/departments")
async def departments(user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[str]:
    return await hospital_specialties(db, user["hospital_id"])


@router.post("/register", status_code=201,
             dependencies=[Depends(RateLimiter(times=5, seconds=300))])
async def register_hospital(data: HospitalSignup, db: AsyncSession = Depends(get_db)) -> dict:
    validate_new_password(data.admin_password.get_secret_value())
    chosen = set(data.departments)
    if chosen.difference(NAMES) or not chosen.difference({OUTPATIENT}):
        raise HTTPException(422, "Choose at least one clinical department for doctor assignments.")
    hospital_id = str(uuid4())
    admin_id = str(uuid4())
    try:
        # Start tenant context before the first write. RLS also protects RETURNING.
        await db.execute(text(
            "SELECT set_config('app.current_hospital_id', :hid, true), "
            "set_config('app.hospital_id', :hid, true), "
            "set_config('app.is_superadmin', 'false', true)"
        ), {"hid": hospital_id})
        hospital = Hospital(id=hospital_id, name=data.hospital_name, slug=data.slug,
                            code=data.slug, abdm_env="MOCK", subscription_tier="TRIAL",
                            has_inhouse_pharmacy=data.has_inhouse_pharmacy)
        db.add(hospital)
        await db.flush()
        admin = User(id=admin_id, email=str(data.admin_email).lower(),
                     full_name=data.admin_name, hashed_password=hash_password(data.admin_password.get_secret_value()),
                     role="HOSPITAL_ADMIN", department="OPD", hospital_id=hospital_id)
        db.add(admin)
        db.add_all(Department(hospital_id=hospital_id, name=name) for name in chosen)
        await db.flush()
        # Stable clinical definitions with codes scoped by hospital.
        for code, name, description in [
            ("NABH-WAIT", "OPD wait time compliance", "OPD visits served within 30 minutes"),
            ("NABH-HYGIENE", "Hand hygiene compliance", "Observed hand hygiene opportunities completed"),
        ]:
            await db.execute(text(
                "INSERT INTO quality_indicators "
                "(name,code,category,description,numerator_description,denominator_description,"
                "target_value,unit,frequency,is_nabh_mandatory,is_active) "
                "VALUES (:name,:code,'Patient Safety',:description,'Compliant events',"
                "'Observed events',95,'%', 'MONTHLY',true,true)"
            ), {"code": code, "name": name, "description": description})
        await (await get_audit_logger()).log(
            db, user_id=admin_id, action=AuditAction.CREATE, entity_type="Hospital",
            entity_id=hospital_id, new_value={"slug": data.slug, "abdm_env": "MOCK"},
        )
        # Return success only after all provisioning work is durable.
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(status_code=409, detail="Hospital slug or administrator email already registered") from exc
        raise
    return {"hospital_id": hospital_id, "admin_id": admin_id, "abdm_env": "MOCK",
            "subscription_tier": "TRIAL", "message": "Hospital registered. Sign in with your administrator account."}


@router.get("/document-header")
async def document_header(response: Response, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return letterhead.preview(await letterhead.header_for(db, user["hospital_id"]))


@router.put("/document-header")
@router.delete("/document-header")
async def change_document_header(request: Request, response: Response, user: dict = Depends(get_current_user),
                                 db: AsyncSession = Depends(get_db)):
    if user["role"] not in {"HOSPITAL_ADMIN", "BILLING_CLERK", "FRONT_DESK"}:
        raise HTTPException(403, "You cannot manage the hospital letterhead.")
    image = None
    if request.method == "PUT":
        if request.headers.get("content-type") not in {"image/png", "image/jpeg"}:
            raise HTTPException(415, "Choose a PNG or JPEG file.")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > letterhead.MAX_BYTES:
                raise HTTPException(413, "Choose a file up to 2 MB.")
            raw.extend(chunk)
        image = await run_in_threadpool(letterhead.normalize, bytes(raw))
    hid = user["hospital_id"]
    updated = await db.scalar(text("""
        UPDATE public.hospitals SET document_header=:image
        WHERE id=:hid AND id=public.hms_current_hospital_id() AND NOT is_deleted RETURNING id
    """), {"image": image, "hid": hid})
    if not updated:
        raise HTTPException(404, "Hospital not found")
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="DocumentHeader",
        entity_id=hid, new_value={"configured": image is not None},
    )
    response.headers["Cache-Control"] = "private, no-store"
    return letterhead.preview(image)
