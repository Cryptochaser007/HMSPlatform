"""Local M4 registration rehearsal using normalized connector evidence, never self-attested verification."""
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import Field, TypeAdapter
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm.m4_evidence import _audit, doctor
from app.abdm.m4_registry import Binding, Code, Evidence, Name, binding, one
from app.core.encryption import decrypt_field, encrypt_field


class Application(Evidence):
    action: Literal["CREATE", "UPDATE"]
    revision: Code | None = None
    name: Name


class Facility(Application):
    kind: Literal["HFR"]
    facility_type: Code
    ownership: Code
    address: Name
    pincode: str = Field(pattern=r"^[1-9][0-9]{5}$")
    inpatient: bool
    beds: int = Field(ge=0, le=100000)


class Professional(Application):
    kind: Literal["HPR"]
    registration_number: Code
    hpr_id: Code
    council: Code
    qualification: Code
    consent: bool


Form = Annotated[Facility | Professional, Field(discriminator="kind")]
forms: TypeAdapter[Form] = TypeAdapter(Form)


class Correction(Evidence):
    version: int = Field(gt=0)
    form: Form


class Submission(Evidence):
    version: int = Field(gt=0)
    confirm: bool


class Identity(Evidence):
    userId: Code
    hprId: Code
    registrationNumber: Code
    council: Code
    authenticated: bool
    contactVerified: bool
    expiresAt: int
    hprToken: str = Field(min_length=1, max_length=8192, pattern=r"^\S+$", repr=False)


class Receipt(Evidence):
    kind: Literal["HFR", "HPR"]
    applicationId: Code
    targetId: Code
    trackingId: Code
    status: Literal["SUBMITTED", "APPROVED", "REJECTED"]


async def _validate(db: AsyncSession, b: Binding, form: Form) -> tuple[str, str]:
    if (form.action == "UPDATE") != bool(form.revision):
        raise HTTPException(422, "Only updates require the current registry revision")
    if isinstance(form, Facility):
        if form.inpatient != (form.beds > 0):
            raise HTTPException(422, "Check inpatient capacity")
        subject, target = b.hospital, b.facility
        required = {"facility_type": form.facility_type, "ownership": form.ownership}
    else:
        if not form.consent:
            raise HTTPException(403, "Professional consent required")
        user = await doctor(db, b, form.registration_number)
        if user.full_name.casefold().split() != form.name.casefold().split():
            raise HTTPException(409, "Professional identity mismatch")
        subject, target = str(user.id), form.hpr_id
        required = {"council": form.council, "qualification": form.qualification}
    codes = (await b.call("master.codes", kind=form.kind)).get("codes")
    if not isinstance(codes, dict) or any(not isinstance(codes.get(key), list) or value not in codes[key]
                                          for key, value in required.items()):
        raise HTTPException(422, "Current registry codes required")
    return subject, target


def _scope(b: Binding, actor: str, key: UUID) -> dict:
    return {"id": key, "hid": UUID(b.hospital), "actor": UUID(actor), "mode": b.mode,
            "bridge": b.bridge, "facility": b.facility}


async def _load(db: AsyncSession, params: dict, lock: bool = False) -> dict:
    query = """SELECT * FROM abdm_registry_drafts WHERE id=:id AND hospital_id=:hid AND actor_id=:actor
               AND mode=:mode AND bridge_id=:bridge AND facility_id=:facility"""
    row = (await db.execute(text(query + (" FOR UPDATE" if lock else "")), params)).mappings().first()
    if not row:
        raise HTTPException(404, "Application not found")
    return dict(row)


def _summary(row: dict) -> dict:
    return {k: row[k] for k in ("id", "kind", "version", "state", "tracking_id")}


async def review(db: AsyncSession, actor: str, key: UUID) -> dict:
    row = await _load(db, _scope(binding(), actor, key))
    result = _summary(row)
    if row["encrypted_form"]:
        result["form"] = forms.validate_json(decrypt_field(row["encrypted_form"])).model_dump(exclude_none=True)
    return result


async def draft(db: AsyncSession, actor: str, form: Form) -> dict:
    b = binding()
    subject, _ = await _validate(db, b, form)
    scope = _scope(b, actor, uuid4())
    try:
        await db.execute(text("""INSERT INTO abdm_registry_drafts
            (id,hospital_id,actor_id,mode,bridge_id,facility_id,kind,subject_id,operation,encrypted_form,state)
            VALUES(:id,:hid,:actor,:mode,:bridge,:facility,:kind,:subject,:action,:body,'DRAFT')"""),
            scope | {"kind": form.kind, "subject": UUID(subject), "action": form.action,
                     "body": encrypt_field(form.model_dump_json())})
    except IntegrityError:
        raise HTTPException(409, "An application is already open") from None
    await _audit(db, "M4_APPLICATION", actor, str(scope["id"]), "DRAFT")
    return _summary(await _load(db, scope))


async def correct(db: AsyncSession, actor: str, key: UUID, change: Correction) -> dict:
    b = binding()
    scope = _scope(b, actor, key)
    row = await _load(db, scope, lock=True)
    if row["state"] != "DRAFT" or row["version"] != change.version:
        raise HTTPException(409, "Only the current unsubmitted draft can be edited")
    previous = forms.validate_json(decrypt_field(row["encrypted_form"]))
    subject, target = await _validate(db, b, change.form)
    if (row["kind"] != change.form.kind or row["operation"] != change.form.action
            or str(row["subject_id"]) != subject or (isinstance(previous, Professional) and previous.hpr_id != target)):
        raise HTTPException(409, "Cannot reassign a registration")
    await db.execute(text("""UPDATE abdm_registry_drafts SET version=version+1, updated_at=now(),
        encrypted_form=:body WHERE hospital_id=:hid AND id=:id"""),
        scope | {"body": encrypt_field(change.form.model_dump_json())})
    await _audit(db, "M4_APPLICATION", actor, str(key), "CORRECTED")
    return _summary(await _load(db, scope))


async def _submit(b: Binding, form: Form, subject: str, target: str, key: UUID) -> dict:
    current = await b.call("registration.lookup", kind=form.kind, targetId=target)
    if (current.get("targetId") != target or current.get("owned") is not True
            or current.get("exists") is not (form.action == "UPDATE")
            or current.get("revision") != form.revision):
        raise HTTPException(409, "Registry ownership or version conflict")
    extra = {}
    if isinstance(form, Professional):
        identity = one(Identity, await b.call("professional.identity", userId=subject, hprId=target, consent=True))
        if (not identity.authenticated or not identity.contactVerified or identity.userId != subject
                or identity.hprId != target or identity.council != form.council
                or identity.registrationNumber != form.registration_number
                or identity.expiresAt <= datetime.now(UTC).timestamp()):
            raise HTTPException(403, "Current professional authentication required")
        extra["hprToken"] = identity.hprToken
    return await b.call("registration.submit", applicationId=str(key), idempotencyKey=str(key),
                        targetId=target, form=form.model_dump(), **extra)


async def advance(db: AsyncSession, actor: str, key: UUID, submit: Submission | None) -> dict:
    b = binding()
    scope = _scope(b, actor, key)
    row = await _load(db, scope, lock=True)
    if submit and not submit.confirm:
        raise HTTPException(422, "Explicit confirmation required")
    if row["state"] in ("REJECTED", "APPROVED") or (submit and row["state"] == "SUBMITTED"):
        return _summary(row)
    form = forms.validate_json(decrypt_field(row["encrypted_form"]))
    target = b.facility if isinstance(form, Facility) else form.hpr_id
    if submit:
        if row["version"] != submit.version:
            raise HTTPException(409, "Review the current draft")
        subject, target = await _validate(db, b, form)
        if str(row["subject_id"]) != subject:
            raise HTTPException(409, "Application owner changed")
        result = await _submit(b, form, subject, target, key)
    else:
        if row["state"] != "SUBMITTED":
            raise HTTPException(409, "Application has not been submitted")
        result = await b.call("registration.status", kind=form.kind, trackingId=row["tracking_id"])
    receipt = one(Receipt, result)
    if (receipt.kind != form.kind or receipt.applicationId != str(key) or receipt.targetId != target
            or receipt.trackingId in (str(key), target) or (submit and receipt.status != "SUBMITTED")
            or (not submit and receipt.trackingId != row["tracking_id"])):
        raise HTTPException(409, "Registration receipt mismatch")
    if receipt.status == row["state"]:
        return _summary(row)
    try:
        await db.execute(text("""UPDATE abdm_registry_drafts SET tracking_id=:tracking, state=:state,
            encrypted_form=:body, version=version+1, updated_at=now() WHERE id=:id AND hospital_id=:hid"""),
            scope | {"state": receipt.status, "tracking": receipt.trackingId,
                     "body": row["encrypted_form"] if submit else None})
    except IntegrityError:
        raise HTTPException(409, "Tracking identifier conflict") from None
    await _audit(db, "M4_APPLICATION", actor, str(key), receipt.status)
    return _summary(await _load(db, scope))
