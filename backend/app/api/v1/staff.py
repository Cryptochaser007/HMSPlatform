"""Hospital staff directory. Linked accounts keep their original clinical UUID."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.credential_route import CredentialRoute
from app.core.database import get_db
from app.core.dependencies import RateLimiter
from app.core.password_policy import validate_new_password
from app.core.security import (
    hash_password,
    is_demo_identity,
    require_roles,
    security_redis,
    verify_password,
)
from app.schemas.user import UserCreate
from app.services import staff_email
from app.services.auth_service import auth_service
from app.services.departments import canonical, doctor_department

router = APIRouter(prefix="/staff", tags=["Staff directory"], route_class=CredentialRoute)
admin = require_roles("HOSPITAL_ADMIN")
Category = Literal[
    "DOCTOR",
    "NURSE",
    "WARD_ATTENDANT",
    "HOUSEKEEPING",
    "PHARMACIST",
    "LAB_TECHNICIAN",
    "RADIOLOGIST",
    "BILLING_CLERK",
    "FRONT_DESK",
    "OTHER",
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=255)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Department = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class StaffDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: Name
    staff_code: Code | None = None
    department: Department | None = None


class StaffEdit(StaffDetails):
    email: EmailStr | None = None
    password: SecretStr | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def check_pair(self):
        if (self.email is None) != (self.password is None):
            raise ValueError("Enter both the sign-in email and initial password")
        return self


LOGIN_ROLES = {"NURSE", "PHARMACIST", "LAB_TECHNICIAN", "RADIOLOGIST", "BILLING_CLERK", "FRONT_DESK"}


class StaffCreate(StaffEdit):
    category: Category

    @model_validator(mode="after")
    def check_credentials(self):
        if self.category == "DOCTOR":
            if not self.email or not self.password:
                raise ValueError("Doctor account credentials are required")
        elif self.category not in LOGIN_ROLES and self.email is not None:
            raise ValueError("Directory-only entries do not accept credentials")
        return self


# Accounts created before this migration or via staff signup appear immediately,
# including when their hospital has not yet assigned an employee code.
DIRECTORY = """
    SELECT u.id, u.full_name, u.role::text AS category, u.department, d.staff_code,
           true AS has_account, u.is_active, u.email, u.last_login, u.desk_collect, u.desk_print,
           d.archived_at, d.separation_date, d.archive_reason, d.deactivation_reason
      FROM public.users u LEFT JOIN public.staff_directory d
        ON d.hospital_id = u.hospital_id AND d.user_id = u.id
     WHERE u.hospital_id = :hid AND NOT u.is_deleted
       AND u.role::text NOT IN ('HOSPITAL_ADMIN','SUPER_ADMIN')
    UNION ALL
    SELECT id, full_name, category, department, staff_code, false, true, NULL, NULL, false, false,
           archived_at, separation_date, archive_reason, deactivation_reason
      FROM public.staff_directory
     WHERE hospital_id = :hid AND user_id IS NULL
"""


@router.get("")
async def list_staff(user: dict = Depends(admin), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(
        text(DIRECTORY + " ORDER BY full_name, id"), {"hid": user["hospital_id"]}
    )
    return [{**row, "department": (canonical(row["department"]) or row["department"])
             if row["category"] == "DOCTOR" else row["department"]} for row in rows.mappings()]


PREFIXES = {
    "DOCTOR": "DOC", "NURSE": "NUR", "WARD_ATTENDANT": "WDA", "HOUSEKEEPING": "HSK",
    "PHARMACIST": "PHA", "LAB_TECHNICIAN": "LAB", "RADIOLOGIST": "RAD",
    "BILLING_CLERK": "BIL", "FRONT_DESK": "FDS", "OTHER": "OTH",
}


async def assign_code(db: AsyncSession, params: dict[str, Any]) -> str:
    # Serialize generated and manually entered codes within this hospital and role.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                     {"scope": f"staff:{params['hid']}:{params['category']}"})
    if params["staff_code"]:
        return params["staff_code"]
    existing = await db.scalar(text("""
        SELECT staff_code FROM public.staff_directory WHERE hospital_id=:hid AND id=:id
    """), params)
    if existing:
        return existing
    prefix = PREFIXES[params["category"]]
    number = await db.scalar(text("""
        SELECT coalesce(max(substring(staff_code from 5)::bigint), 0) + 1
        FROM public.staff_directory
        WHERE hospital_id=:hid AND category=:category AND staff_code ~* :pattern
    """), {**params, "pattern": "^" + prefix + "-[0-9]{4,15}$"})
    return f"{prefix}-{number:04d}"


async def save_profile(
    db: AsyncSession,
    details: StaffDetails,
    user: dict,
    member_id: str,
    category: str,
    linked: bool,
    action: AuditAction,
):
    params: dict[str, Any] = {
        **details.model_dump(include={"full_name", "department", "staff_code"}),
        "id": member_id,
        "hid": user["hospital_id"],
        "category": category,
        "account": member_id if linked else None,
    }
    params["staff_code"] = await assign_code(db, params)
    if linked:
        params.update(full_name=None, department=None)
    await db.execute(
        text("""
        INSERT INTO public.staff_directory (id,hospital_id,category,user_id,staff_code,full_name,department)
        VALUES (:id,:hid,:category,:account,:staff_code,:full_name,:department)
        ON CONFLICT (id) DO UPDATE SET staff_code=excluded.staff_code,
            full_name=excluded.full_name, department=excluded.department
        WHERE staff_directory.hospital_id=excluded.hospital_id
    """),
        params,
    )
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=action, entity_type="StaffMember", entity_id=member_id
    )
    return {"id": member_id, "staff_code": params["staff_code"]}


@router.post("", status_code=201, dependencies=[Depends(RateLimiter(times=30, seconds=60))])
async def add_staff(
    data: StaffCreate, user: dict = Depends(admin), db: AsyncSession = Depends(get_db)
):
    member_id = str(uuid4())
    try:
        linked = data.email is not None
        if data.email is not None and data.password is not None:
            account = await auth_service.register_user(
                db,
                UserCreate(
                    full_name=data.full_name,
                    department=data.department,
                    email=str(data.email),
                    password=data.password.get_secret_value(),
                    role=data.category,
                ),
            )
            member_id = str(account.id)
        return await save_profile(
            db, data, user, member_id, data.category, linked, AuditAction.CREATE
        )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise HTTPException(409, "Staff ID or account already in use") from exc


class EmploymentChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["archive", "restore"]
    reason: Literal["Resigned", "Retired", "Contract ended", "Transferred", "Other"] | None = None
    separation_date: date | None = None


async def lock_member(db: AsyncSession, params: dict) -> None:
    # Legacy logins can lack a directory row. Serialize profile and lifecycle changes too.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                     {"key": f"employee:{params['hid']}:{params['id']}"})


async def ensure_directory(db: AsyncSession, params: dict, category: str) -> None:
    if await db.scalar(text("SELECT id FROM public.staff_directory WHERE hospital_id=:hid AND id=:id"), params):
        return
    values = {**params, "category": category, "staff_code": None}
    values["staff_code"] = await assign_code(db, values)
    await db.execute(text("""
        INSERT INTO public.staff_directory(id,hospital_id,category,user_id,staff_code)
        VALUES (:id,:hid,:category,:id,:staff_code)
    """), values)


@router.put("/{member_id}/employment")
async def employment(member_id: UUID, data: EmploymentChange,
                     user: dict = Depends(admin), db: AsyncSession = Depends(get_db)):
    archive = data.action == "archive"
    if archive:
        if not data.reason or not data.separation_date or data.separation_date > datetime.now(ZoneInfo("Asia/Kolkata")).date():
            raise HTTPException(422, "Choose a reason and a separation date no later than today (IST)")
    elif data.reason or data.separation_date:
        raise HTTPException(422, "Separation details apply only to archival")
    params = {"hid": user["hospital_id"], "id": str(member_id)}
    await lock_member(db, params)
    row = (await db.execute(text(f"SELECT * FROM ({DIRECTORY}) AS roster WHERE id=:id"), params)).mappings().one_or_none()
    if row is None or row["category"] not in PREFIXES:
        raise HTTPException(404, "Employee not found")
    if bool(row["archived_at"]) == archive:
        raise HTTPException(409, "Employment status changed. Refresh and retry.")
    if row["has_account"]:
        await ensure_directory(db, params, row["category"])
        await db.execute(text("""
            UPDATE public.users SET is_active=false, desk_collect=false, desk_print=false,
                tokens_valid_after=clock_timestamp()
            WHERE hospital_id=:hid AND id=:id AND NOT is_deleted
        """), params)
        await (await security_redis()).delete(f"auth:session:{member_id}")
    await db.execute(text("""
        UPDATE public.staff_directory SET archived_at=CASE WHEN :archive THEN clock_timestamp() END,
            separation_date=:day, archive_reason=:reason, archived_by=:actor
        WHERE hospital_id=:hid AND id=:id
    """), {**params, "archive": archive, "day": data.separation_date, "reason": data.reason,
           "actor": user["user_id"] if archive else None})
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="StaffEmployment",
        entity_id=str(member_id), old_value={"archived": bool(row["archived_at"]), "reason": row["archive_reason"],
            "separation_date": str(row["separation_date"]) if row["separation_date"] else None},
        new_value=data.model_dump(mode="json"),
    )
    return {"action": data.action}


@router.put("/{member_id}")
async def edit_staff(
    member_id: UUID,
    data: StaffEdit,
    user: dict = Depends(admin),
    db: AsyncSession = Depends(get_db),
):
    params = {"hid": user["hospital_id"], "id": str(member_id)}
    await lock_member(db, params)
    # Serialize directory edits with account activation, preserving the staff UUID.
    await db.execute(text("SELECT id FROM public.staff_directory WHERE hospital_id=:hid AND id=:id FOR UPDATE"), params)
    member = (
        (await db.execute(text(f"SELECT * FROM ({DIRECTORY}) AS roster WHERE id=:id"), params))
        .mappings()
        .one_or_none()
    )
    if member is None:
        raise HTTPException(404, "Staff member not found")
    if member["archived_at"]:
        raise HTTPException(409, "Restore this employee before editing")
    if member["category"] == "DOCTOR":
        data.department = await doctor_department(db, user["hospital_id"], data.department)
    try:
        if data.email is not None and data.password is not None:
            if member["has_account"] or member["category"] not in LOGIN_ROLES:
                raise HTTPException(409, "This entry cannot be provisioned.")
            await auth_service.register_user(
                db, UserCreate(full_name=data.full_name, department=data.department, email=str(data.email),
                               password=data.password.get_secret_value(), role=member["category"]),
                directory_id=str(member_id),
            )
            await db.execute(text("""
                UPDATE public.staff_directory SET user_id=id, full_name=NULL, department=NULL
                WHERE hospital_id=:hid AND id=:id AND category=:category AND user_id IS NULL
            """), {**params, "category": member["category"]})
            return await save_profile(db, data, user, str(member_id), member["category"], True, AuditAction.UPDATE)
        if member["has_account"]:
            await db.execute(
                text("""UPDATE public.users SET full_name=:full_name, department=:department
                WHERE hospital_id=:hid AND id=:id AND NOT is_deleted"""),
                {**params, "full_name": data.full_name, "department": data.department},
            )
        return await save_profile(
            db,
            data,
            user,
            str(member_id),
            member["category"],
            member["has_account"],
            AuditAction.UPDATE,
        )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise HTTPException(409, "Staff ID or account already in use") from exc


class CashierAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    desk_collect: bool
    desk_print: bool


class AccountChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Literal["Leave", "Access suspended", "Role change", "Other"] | None = None
    cashier_review: CashierAccess | None = None
    action: Literal["revoke", "reset", "deactivate", "reactivate"]
    password: SecretStr | None = Field(default=None, repr=False)


@router.put("/{member_id}/account", dependencies=[Depends(RateLimiter(times=15, seconds=60))])
async def manage_account(member_id: UUID, data: AccountChange,
                         user: dict = Depends(admin), db: AsyncSession = Depends(get_db)):
    if (data.action == "reset") != (data.password is not None):
        raise HTTPException(422, "Supply a password only for resets")
    params = {"id": member_id, "hid": user["hospital_id"]}
    await lock_member(db, params)
    if await db.scalar(text("SELECT archived_at FROM public.staff_directory WHERE hospital_id=:hid AND id=:id"), params):
        raise HTTPException(409, "Restore this employee before managing login")
    row = (await db.execute(text("""
        SELECT role::text AS category, is_active, desk_collect, desk_print FROM public.users
        WHERE id=:id AND hospital_id=:hid AND NOT is_deleted FOR UPDATE
    """), params)).mappings().one_or_none()
    if not row or row["category"] not in LOGIN_ROLES | {"DOCTOR"}:
        raise HTTPException(404, "Staff account not found")
    if (data.action == "deactivate") != bool(data.reason):
        raise HTTPException(422, "Choose a reason only for deactivation")
    review = data.cashier_review
    if (data.action == "reactivate" and row["category"] == "FRONT_DESK") != (review is not None):
        raise HTTPException(422, "Review cashier permissions only when reactivating Front Desk staff")
    if data.action == "revoke":
        if not row["is_active"]:
            raise HTTPException(409, "Login already inactive")
        await db.execute(text("""
            UPDATE public.users SET tokens_valid_after=clock_timestamp()
            WHERE id=:id AND hospital_id=:hid
        """), params)
    elif data.password is not None:
        password = data.password.get_secret_value()
        validate_new_password(password)
        await db.execute(text("""
            UPDATE public.users SET hashed_password=:digest, tokens_valid_after=clock_timestamp()
            WHERE id=:id AND hospital_id=:hid
        """), {**params, "digest": hash_password(password)})
    else:
        active = data.action == "reactivate"
        if active == row["is_active"]:
            raise HTTPException(409, "Account status has changed. Refresh and retry.")
        if not active:
            await ensure_directory(db, params, row["category"])
        await db.execute(text("""
            UPDATE public.staff_directory SET deactivation_reason=:why WHERE hospital_id=:hid AND id=:id
        """), {**params, "why": data.reason})
        await db.execute(text("""
            UPDATE public.users SET is_active=:active,
                desk_collect=:collect, desk_print=:print_access, tokens_valid_after=clock_timestamp()
            WHERE id=:id AND hospital_id=:hid
        """), {**params, "active": active,
               "collect": review.desk_collect if review else row["desk_collect"],
               "print_access": review.desk_print if review else row["desk_print"]})
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="StaffAccount",
        entity_id=str(member_id), old_value={k: row[k] for k in ("is_active", "desk_collect", "desk_print")},
        new_value={"operation": data.action, "reason": data.reason, **(review.model_dump() if review else {})},
    )
    await (await security_redis()).delete(f"auth:session:{member_id}")
    return {"action": data.action}



@router.put("/{member_id}/cashier")
async def cashier_access(member_id: UUID, data: CashierAccess,
                         user: dict = Depends(admin), db: AsyncSession = Depends(get_db)):
    params = {"id": member_id, "hid": user["hospital_id"], **data.model_dump()}
    previous = (await db.execute(text("""
        SELECT is_active, desk_collect, desk_print FROM public.users
        WHERE hospital_id=:hid AND id=:id AND role='FRONT_DESK' AND NOT is_deleted FOR UPDATE
    """), params)).mappings().one_or_none()
    if previous is None:
        raise HTTPException(404, "Front Desk account not found")
    if not previous["is_active"]:
        raise HTTPException(409, "Account inactive. Review permissions during reactivation.")
    await db.execute(text("""
        UPDATE public.users SET desk_collect=:desk_collect, desk_print=:desk_print
        WHERE hospital_id=:hid AND id=:id AND role='FRONT_DESK' AND NOT is_deleted
    """), params)
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="CashierAccess",
        entity_id=str(member_id), old_value=dict(previous), new_value=data.model_dump(),
    )
    return data


class EmailChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    password: SecretStr = Field(repr=False, max_length=256)
    code: str | None = Field(default=None, pattern=r"^[0-9]{6}$", repr=False)


@router.put("/{member_id}/email", dependencies=[Depends(RateLimiter(times=8, seconds=900))])
async def change_email(member_id: UUID, data: EmailChange,
                       user: dict = Depends(admin), db: AsyncSession = Depends(get_db)):
    params = {"id": member_id, "hid": user["hospital_id"], "actor": user["user_id"]}
    digest = await db.scalar(text("""
        SELECT hashed_password FROM public.users WHERE id=:actor AND hospital_id=:hid
          AND is_active AND NOT is_deleted AND role='HOSPITAL_ADMIN'
    """), params)
    if not digest or not verify_password(data.password.get_secret_value(), digest):
        raise HTTPException(403, "Confirm your administrator password")
    await lock_member(db, params)
    row = (await db.execute(text("""
        SELECT email, role::text AS category, is_active, tokens_valid_after FROM public.users
        WHERE id=:id AND hospital_id=:hid AND NOT is_deleted FOR UPDATE
    """), params)).mappings().one_or_none()
    if not row or row["category"] not in LOGIN_ROLES | {"DOCTOR"}:
        raise HTTPException(404, "Staff account not found")
    address = str(data.email).lower().strip()
    if not row["is_active"] or address == row["email"].lower() or is_demo_identity(address):
        raise HTTPException(409, "Use a different work email for an active account")
    context = f"{params['hid']}:{member_id}:{params['actor']}:{row['tokens_valid_after']}:{row['email']}"
    if data.code is None:
        await staff_email.send(context, address)
        return {"sent": True}
    await staff_email.consume(context, address, data.code)
    try:
        await db.execute(text("""
            UPDATE public.users SET email=:email, tokens_valid_after=clock_timestamp()
            WHERE hospital_id=:hid AND id=:id
        """), {**params, "email": address})
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(409, "Email unavailable") from None
        raise
    await (await security_redis()).delete(f"auth:session:{member_id}")
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.UPDATE, entity_type="StaffAccount",
        entity_id=str(member_id), new_value={"operation": "email_verified"},
    )
    return {"updated": True}


@router.get("/{member_id}/activity")
async def activity(member_id: UUID, page: int = Query(1, ge=1, le=100000),
                   user: dict = Depends(admin), db: AsyncSession = Depends(get_db)):
    params = {"hid": user["hospital_id"], "id": member_id, "offset": (page - 1) * 20}
    member = (await db.execute(text(f"SELECT * FROM ({DIRECTORY}) AS roster WHERE id=:id"), params)).mappings().one_or_none()
    if not member:
        raise HTTPException(404, "Employee not found")
    rows = (await db.execute(text("""
        SELECT a.created_at, a.action::text AS action, a.entity_type, u.full_name AS actor,
               a.new_value->>'operation' AS operation, a.new_value->>'action' AS employment,
               a.new_value->>'reason' AS reason, a.new_value->>'separation_date' AS separation,
               a.new_value->>'desk_collect' AS collect, a.new_value->>'desk_print' AS printing
          FROM public.audit_logs a
          LEFT JOIN public.users u ON u.id=a.user_id AND u.hospital_id=a.hospital_id
         WHERE a.hospital_id=:hid AND a.entity_id=:id AND
            (a.entity_type IN ('StaffMember','StaffEmployment','StaffAccount','CashierAccess')
             OR (a.entity_type='User' AND a.action::text IN ('CREATE','LOGIN','LOGOUT')))
         ORDER BY a.created_at DESC,a.id DESC LIMIT 21 OFFSET :offset
    """), params)).mappings().all()
    items = []
    for r in rows[:20]:
        labels = {
            "User": {"LOGIN": "Signed in", "LOGOUT": "Signed out", "CREATE": "Login created"}.get(r["action"]),
            "StaffMember": "Staff added" if r["action"] == "CREATE" else "Staff details updated",
            "StaffAccount": {"deactivate": "Login deactivated", "reactivate": "Login reactivated",
                             "reset": "Password reset", "revoke": "Sessions ended",
                             "email_verified": "Login email verified and changed"}.get(r["operation"]),
            "StaffEmployment": {"archive": "Employee archived", "restore": "Employee restored"}.get(r["employment"]),
            "CashierAccess": "Cashier permissions changed",
        }
        detail = ""
        if r["entity_type"] in {"StaffAccount", "StaffEmployment"}:
            detail = " · ".join(x for x in [r["reason"], r["separation"]] if x)
        if r["collect"] is not None and r["entity_type"] in {"StaffAccount", "CashierAccess"}:
            detail = "Collection {} · Printing {}".format(
                "on" if r["collect"] == "true" else "off", "on" if r["printing"] == "true" else "off")
        items.append({"at": r["created_at"], "actor": r["actor"] or "System",
                      "label": labels.get(r["entity_type"]) or "Account updated", "detail": detail})
    last_failure = None
    if member["has_account"]:
        value = await (await security_redis()).get(f"auth:fail:{member['email'].lower()}:last_failed")
        if value:
            last_failure = datetime.fromisoformat(value.decode() if isinstance(value, bytes) else value)
    return {"items": items, "more": len(rows) > 20, "last_failure": last_failure,
            "email_enabled": staff_email.enabled()}
