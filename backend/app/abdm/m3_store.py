"""Restricted HIU persistence. Store only encrypted identifiers, keys and viewer projections."""
import json
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import JSON, DateTime, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core import database
from app.core.audit import AuditAction, AuditLogger
from app.core.encryption import decrypt_field, encrypt_field


class ExchangeBase(DeclarativeBase):
    type_annotation_map: ClassVar[dict] = {datetime: DateTime(timezone=True)}


class Request(ExchangeBase):
    __tablename__ = "abdm_hiu_requests"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    hospital_id: Mapped[UUID]
    mode: Mapped[str]
    hiu_id: Mapped[str]
    encounter_id: Mapped[UUID]
    doctor_id: Mapped[UUID]
    patient_id: Mapped[UUID]
    gateway_id: Mapped[str | None]
    status_id: Mapped[str | None]
    identity_cipher: Mapped[str | None]
    hi_types: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime]
    date_from: Mapped[datetime]
    date_to: Mapped[datetime]
    erase_at: Mapped[datetime]
    state: Mapped[str]


class Grant(ExchangeBase):
    __tablename__ = "abdm_hiu_grants"
    hospital_id: Mapped[UUID] = mapped_column(primary_key=True)
    consent_id: Mapped[str] = mapped_column(primary_key=True)
    request_id: Mapped[UUID]
    fetch_id: Mapped[str]
    hip_id: Mapped[str | None]
    signed_cipher: Mapped[str | None]
    erase_at: Mapped[datetime]
    state: Mapped[str]
    exchange_id: Mapped[str | None]
    txn: Mapped[str | None]
    key_cipher: Mapped[str | None]
    key_expiry: Mapped[datetime | None]
    page_count: Mapped[int | None]
    received_at: Mapped[datetime | None]


class Page(ExchangeBase):
    __tablename__ = "abdm_hiu_pages"
    hospital_id: Mapped[UUID] = mapped_column(primary_key=True)
    consent_id: Mapped[str] = mapped_column(primary_key=True)
    page_no: Mapped[int] = mapped_column(primary_key=True)
    digest: Mapped[str]
    document_hash: Mapped[str]
    record_cipher: Mapped[str | None]


def seal(value: dict) -> str:
    return encrypt_field(json.dumps(value, allow_nan=False))


def unseal(value: str) -> dict[str, Any]:
    return json.loads(decrypt_field(value))


async def retire(db: AsyncSession, grant: Grant, state: str) -> None:
    grant.state = state
    grant.key_cipher = grant.signed_cipher = None
    await db.execute(update(Page).where(
        Page.hospital_id == grant.hospital_id, Page.consent_id == grant.consent_id
    ).values(record_cipher=None))
    await AuditLogger().log(db, action=AuditAction.UPDATE, entity_type="HIU_RETIRE",
                            entity_id=str(grant.request_id), new_value={"state": state})


async def expire_due(db: AsyncSession, hospital: UUID) -> None:
    """Also callable from a tenant-scoped maintenance job. Reads enforce deadlines independently."""
    now = datetime.now(UTC)
    await db.execute(update(Request).where(
        Request.hospital_id == hospital, Request.erase_at <= now, Request.identity_cipher.is_not(None)
    ).values(state="EXPIRED", identity_cipher=None))
    due = select(Grant).where(Grant.hospital_id == hospital, Grant.erase_at <= now,
                              Grant.state.in_(("PENDING", "GRANTED"))).with_for_update()
    for grant in (await db.scalars(due)).all():
        await retire(db, grant, "EXPIRED")
    await db.execute(update(Grant).where(Grant.hospital_id == hospital, Grant.key_expiry <= now,
                                        Grant.key_cipher.is_not(None)).values(key_cipher=None))


async def sweep_hospital(hospital: UUID) -> None:
    """Scoped job entry point for hospitals without active viewers. No cross-tenant scan."""
    async with database.async_session_factory.begin() as db:
        await database.require_rls_runtime_role(db)
        await database.set_db_scope(db, str(hospital))
        await expire_due(db, hospital)
