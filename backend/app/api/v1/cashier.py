"""Exact-patient OPD collections only. No general access to the billing router."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.billing import invoice_pdf
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.billing import PaymentMethod
from app.schemas.billing import PaymentCreate, PositiveMoney
from app.services.billing_service import billing_service
from app.services.desk_access import access

router = APIRouter(prefix="/cashier", tags=["Front Desk"])
Db = Annotated[AsyncSession, Depends(get_db)]
Actor = Annotated[dict, Depends(get_current_user)]


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    uhid: str = Field(min_length=1, max_length=50)


class Collect(Lookup):
    amount: PositiveMoney
    payment_method: PaymentMethod
    payment_id: UUID


@router.get("/access")
async def status(db: Db, user: Actor):
    flags = await access(db, user)
    if flags["desk_collect"]:
        flags["today"] = (
            (
                await db.execute(
                    text("""
          SELECT count(*) AS receipts, coalesce(sum(amount),0) AS received
          FROM public.payments
          WHERE hospital_id=:hid AND received_by=:uid AND NOT is_deleted
          AND (payment_date AT TIME ZONE 'Asia/Kolkata')::date =
              (now() AT TIME ZONE 'Asia/Kolkata')::date
        """),
                    {"hid": user["hospital_id"], "uid": user["user_id"]},
                )
            )
            .mappings()
            .one()
        )
    return flags


async def scoped(db, user, data, bill_id=None):
    ids = (
        (
            await db.execute(
                text("""
        SELECT b.id FROM public.bills b JOIN public.patients p
        ON (p.hospital_id,p.id)=(b.hospital_id,b.patient_id)
        WHERE b.hospital_id=:hid AND NOT b.is_deleted AND NOT p.is_deleted
          AND b.bill_type='OPD' AND p.registration_number=:uhid
          AND b.payment_status <> 'CANCELLED'
          AND (CAST(:bid AS uuid) IS NULL OR b.id=:bid)
        ORDER BY (b.payment_status IN ('PENDING','PARTIAL')) DESC,b.created_at DESC LIMIT 25
    """),
                {"hid": user["hospital_id"], "uhid": data.uhid, "bid": bill_id},
            )
        )
        .scalars()
        .all()
    )
    if bill_id and not ids:
        raise HTTPException(404, "OPD invoice unavailable")
    return ids


@router.post("/lookup")
async def lookup(data: Lookup, db: Db, user: Actor):
    flags = await access(db, user)
    if not any(flags.values()):
        raise HTTPException(403, "Cashier permission required")
    result = []
    for bid in await scoped(db, user, data):
        bill = await billing_service.get_bill(db, str(bid))
        ledger = await billing_service.detail(db, bill)
        info = ledger["bill"]
        due = next((p["balance_due"] for p in ledger["payers"] if p["payer"] == "SELF_PAY"), 0)
        result.append(
            {
                "id": bid,
                "number": info.bill_number,
                "patient": info.patient_name,
                "issued": info.created_at,
                "due": due,
                "total": info.total_amount,
                "status": info.payment_status,
                "receipts": [
                    {"id": p.id, "number": p.receipt_number, "amount": p.amount}
                    for p in ledger["payments"]
                ]
                if flags["desk_print"]
                else [],
            }
        )
    return result


@router.post("/{bill_id}/pay", status_code=201)
async def pay(bill_id: UUID, data: Collect, db: Db, user: Actor):
    await access(db, user, "desk_collect")
    await scoped(db, user, data, bill_id)
    if data.payment_method.value not in {"CASH", "CARD", "UPI"}:
        raise HTTPException(422, "Choose Cash, UPI or Card")
    payment = await billing_service.record_payment(
        db,
        PaymentCreate(
            bill_id=bill_id,
            amount=data.amount,
            payment_id=data.payment_id,
            notes=None,
            transaction_reference=None,
            payment_method=data.payment_method,
        ),
        received_by=user["user_id"],
    )
    return {"receipt_number": payment.receipt_number}


@router.post("/{bill_id}/print")
async def document(
    bill_id: UUID, data: Lookup, db: Db, user: Actor, receipt_id: UUID | None = None
):
    await access(db, user, "desk_print")
    await scoped(db, user, data, bill_id)
    return await invoice_pdf(bill_id, receipt_id, None, user, db)
