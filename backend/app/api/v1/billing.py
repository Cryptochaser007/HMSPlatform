"""Billing and collections endpoints sharing the clinical ledger."""

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.core.audit import AuditAction
from app.core.database import get_db
from app.core.dependencies import PaginationParams, get_pagination
from app.core.rbac import Permission
from app.core.security import get_current_user, require_permissions
from app.models.billing import BillType, PaymentStatus
from app.schemas.billing import (
    BillCreate,
    BillDiscount,
    BillItemCreate,
    BillResponse,
    BillSummary,
    ChargePricing,
    PaymentCreate,
    PaymentInput,
    PaymentResponse,
    RefundInput,
    RefundResponse,
    TariffInput,
    TariffResponse,
)
from app.schemas.ipd import SplitUpdate
from app.services.billing_pdf import render_invoice
from app.services.billing_service import billing_audit, billing_service

router = APIRouter(prefix="/billing", tags=["Billing & Payments"])
can_read = Depends(require_permissions(Permission.BILLING_READ.value))
can_create = Depends(require_permissions(Permission.BILLING_CREATE.value))
can_update = Depends(require_permissions(Permission.BILLING_UPDATE.value))
can_pay = Depends(require_permissions(Permission.PAYMENT_RECEIVE.value))
can_refund = Depends(require_permissions(Permission.BILLING_UPDATE.value, Permission.PAYMENT_RECEIVE.value))


@router.post("/bills", response_model=BillResponse, status_code=201, dependencies=[can_create])
async def generate_bill(
    data: BillCreate, user=Depends(get_current_user), db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.create_bill(db, data, created_by=user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.get("/bills", dependencies=[can_read])
async def list_bills(
    patient_id: UUID | None = None,
    payment_status: PaymentStatus | None = None,
    department: BillType | None = None,
    search: str | None = Query(None, max_length=150),
    pagination: PaginationParams = Depends(get_pagination),
    db=Depends(get_db),
) -> dict[str, Any]:
    return await billing_service.list_bills(
        db, page=pagination.page, page_size=pagination.page_size,
        patient_id=str(patient_id) if patient_id else None,
        payment_status=payment_status, department=department, search=search,
    )


@router.get("/bills/{bill_id}", response_model=BillResponse, dependencies=[can_read])
async def get_bill_details(bill_id: UUID, db=Depends(get_db)) -> BillResponse:
    bill = await billing_service.get_bill(db, str(bill_id))
    return (await billing_service.present_bills(db, [bill]))[0]


@router.get("/bills/{bill_id}/ledger", dependencies=[can_read])
async def get_bill_ledger(bill_id: UUID, db=Depends(get_db)) -> dict[str, Any]:
    return await billing_service.detail(db, await billing_service.get_bill(db, str(bill_id)))


@router.post("/payments", response_model=PaymentResponse, status_code=201, dependencies=[can_pay])
async def record_payment(
    data: PaymentCreate, user=Depends(get_current_user), db=Depends(get_db),
) -> PaymentResponse:
    payment = await billing_service.record_payment(db, data, received_by=user["user_id"])
    return billing_service.present_payment(payment)


@router.post(
    "/bills/{bill_id}/payments", response_model=PaymentResponse, status_code=201,
    dependencies=[can_pay],
)
async def record_bill_payment(
    bill_id: UUID, data: PaymentInput, user=Depends(get_current_user), db=Depends(get_db),
) -> PaymentResponse:
    return await record_payment(PaymentCreate(**data.model_dump(), bill_id=bill_id), user, db)


@router.post(
    "/bills/{bill_id}/refunds", response_model=RefundResponse, status_code=201,
    dependencies=[can_refund],
)
async def refund_payment(
    bill_id: UUID, data: RefundInput, user=Depends(get_current_user), db=Depends(get_db),
) -> dict:
    return await billing_service.refund(db, str(bill_id), data, user["user_id"])


@router.post("/bills/{bill_id}/items", response_model=BillResponse, status_code=201, dependencies=[can_update])
async def add_bill_item(
    bill_id: UUID, data: BillItemCreate, user=Depends(get_current_user), db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.add_item(db, str(bill_id), data, user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.put("/bills/{bill_id}/items/{item_id}/pricing", response_model=BillResponse, dependencies=[can_update])
async def price_bill_item(
    bill_id: UUID, item_id: UUID, data: ChargePricing,
    user=Depends(get_current_user), db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.price_item(db, str(bill_id), str(item_id), data, user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.put("/bills/{bill_id}/discount", response_model=BillResponse, dependencies=[can_update])
async def update_discount(
    bill_id: UUID, data: BillDiscount, user=Depends(get_current_user), db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.set_discount(db, str(bill_id), data.amount, user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.put("/bills/{bill_id}/payer-splits", response_model=BillResponse, dependencies=[can_update])
async def update_payers(
    bill_id: UUID, data: SplitUpdate, user=Depends(get_current_user), db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.set_splits(db, str(bill_id), data.shares, user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.post("/bills/{bill_id}/cancel", response_model=BillResponse, dependencies=[can_update])
async def cancel_bill(
    bill_id: UUID, user=Depends(get_current_user), db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.cancel_bill(db, str(bill_id), user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.get("/summary", response_model=BillSummary, dependencies=[can_read])
async def get_financial_summary(
    period: Literal["today", "monthly"] = "today", db=Depends(get_db),
) -> dict:
    return await billing_service.get_billing_summary(db, period=period)


@router.get("/tariffs", response_model=list[TariffResponse], dependencies=[can_read])
async def get_tariffs(db=Depends(get_db)) -> list[dict]:
    return await billing_service.list_tariffs(db)


@router.put("/tariffs", response_model=TariffResponse, dependencies=[can_update])
async def update_tariff(data: TariffInput, user=Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await billing_service.upsert_tariff(db, data, user["user_id"])


@router.get("/bills/{bill_id}/pdf", dependencies=[can_read], response_class=Response)
async def invoice_pdf(
    bill_id: UUID, receipt_id: UUID | None = None, credit_id: UUID | None = None,
    user=Depends(get_current_user), db=Depends(get_db),
) -> Response:
    if receipt_id and credit_id:
        raise HTTPException(422, "Select one billing document")
    bill = await billing_service.get_bill(db, str(bill_id))
    ledger = await billing_service.detail(db, bill)
    receipt = next((p for p in ledger["payments"] if p.id == receipt_id), None)
    if receipt_id and not receipt:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Receipt not found on this bill")
    credit = next((r for r in ledger["refunds"] if r["id"] == credit_id), None)
    if credit_id and not credit:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credit not found on this bill")
    context = await billing_service.invoice_context(db, bill)
    filename = credit["credit_note_number"] if credit else (receipt.receipt_number if receipt else bill.bill_number)
    safe_filename = "".join(c for c in filename if c.isascii() and (c.isalnum() or c in "-_"))
    report = render_invoice(ledger, context, receipt, credit)
    await billing_audit(db, user["user_id"], "BillingPDF", bill_id, {}, AuditAction.EXPORT)
    return Response(report, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{safe_filename or bill.id}.pdf"',
        "Cache-Control": "private, no-store",
    })
