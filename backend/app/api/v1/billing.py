"""Billing and collections endpoints sharing the clinical ledger."""

import csv
from datetime import date, datetime
from io import StringIO
from typing import Any, Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Query,
    Response,
    status,
)
from pydantic import BaseModel, Field, field_validator
from reportlab.graphics import renderSVG
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from sqlalchemy import text

from app.core.audit import AuditAction
from app.core.database import get_db
from app.core.dependencies import PaginationParams, get_pagination
from app.core.rbac import Permission, Role
from app.core.redis_state import put_json
from app.core.security import get_current_user, require_permissions
from app.models.billing import BillType, PaymentMethod, PaymentStatus
from app.schemas.billing import (
    BillCreate,
    BillDiscount,
    BillItemCreate,
    BillResponse,
    BillSummary,
    ChargePricing,
    ConsultationRateInput,
    ConsultationRateResponse,
    PaymentCreate,
    PaymentInput,
    PaymentResponse,
    RefundInput,
    RefundResponse,
    TariffInput,
    TariffResponse,
    UPISettings,
)
from app.schemas.ipd import SplitUpdate
from app.services.billing_pdf import in_words, render_invoice
from app.services.billing_service import billing_audit, billing_service
from app.services.finance import IST, document_label, report
from app.services.letterhead import header_for


def billing_access(user=Depends(get_current_user)) -> None:
    if user["role"] not in {Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN, Role.BILLING_CLERK}:
        raise HTTPException(403, "Billing access restricted")


router = APIRouter(
    prefix="/billing", tags=["Billing & Payments"], dependencies=[Depends(billing_access)]
)
can_read = Depends(require_permissions(Permission.BILLING_READ.value))
can_create = Depends(require_permissions(Permission.BILLING_CREATE.value))
can_update = Depends(require_permissions(Permission.BILLING_UPDATE.value))
can_pay = Depends(require_permissions(Permission.PAYMENT_RECEIVE.value))
can_refund = Depends(
    require_permissions(Permission.BILLING_UPDATE.value, Permission.PAYMENT_RECEIVE.value)
)
ADMIN_ROLES = {Role.HOSPITAL_ADMIN, Role.SUPER_ADMIN}


def require_billing_admin(user: dict) -> None:
    if user["role"] not in ADMIN_ROLES:
        raise HTTPException(403, "An administrator is required for this billing action")


@router.post("/bills", response_model=BillResponse, status_code=201, dependencies=[can_create])
async def generate_bill(
    data: BillCreate,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.create_bill(
        db,
        data,
        created_by=user["user_id"],
        elevated=user["role"] in ADMIN_ROLES,
    )
    return (await billing_service.present_bills(db, [bill]))[0]


@router.get("/invoice-doctors", dependencies=[can_read])
async def invoice_doctors(db=Depends(get_db)):
    return await billing_service.invoice_doctors(db)


@router.get("/bills", dependencies=[can_read])
async def list_bills(
    patient_id: UUID | None = None,
    payment_status: PaymentStatus | Literal["OUTSTANDING"] | None = None,
    department: BillType | None = None,
    doctor_id: UUID | None = None,
    bill_type: BillType | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    payment_method: PaymentMethod | None = None,
    search: str | None = Query(None, max_length=150),
    pagination: PaginationParams = Depends(get_pagination),
    db=Depends(get_db),
) -> dict[str, Any]:
    return await billing_service.list_bills(
        db,
        page=pagination.page,
        page_size=pagination.page_size,
        patient_id=str(patient_id) if patient_id else None,
        payment_status=payment_status,
        doctor_id=doctor_id,
        department=bill_type or department,
        search=search,
        date_from=date_from,
        date_to=date_to,
        payment_method=payment_method,
    )


@router.get("/bills/{bill_id}", response_model=BillResponse, dependencies=[can_read])
async def get_bill_details(bill_id: UUID, db=Depends(get_db)) -> BillResponse:
    bill = await billing_service.get_bill(db, str(bill_id))
    return (await billing_service.present_bills(db, [bill]))[0]


@router.get("/bills/{bill_id}/ledger", dependencies=[can_read])
async def get_bill_ledger(bill_id: UUID, db=Depends(get_db)) -> dict[str, Any]:
    bill = await billing_service.get_bill(db, str(bill_id))
    return {
        **await billing_service.detail(db, bill),
        "context": {
            **await billing_service.invoice_context(db, bill),
            "amount_in_words": in_words(bill.total_amount),
        },
    }


@router.post("/payments", response_model=PaymentResponse, status_code=201, dependencies=[can_pay])
async def record_payment(
    data: PaymentCreate,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> PaymentResponse:
    payment = await billing_service.record_payment(db, data, received_by=user["user_id"])
    return billing_service.present_payment(payment)


@router.post(
    "/bills/{bill_id}/payments",
    response_model=PaymentResponse,
    status_code=201,
    dependencies=[can_pay],
)
async def record_bill_payment(
    bill_id: UUID,
    data: PaymentInput,
    background: BackgroundTasks,
    user=Depends(get_current_user),
    db=Depends(get_db),
    idempotency_key: str | None = Header(
        None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"
    ),
) -> PaymentResponse:
    payment = await billing_service.record_payment(
        db,
        PaymentCreate(**data.model_dump(), bill_id=bill_id),
        received_by=user["user_id"],
        idempotency_key=idempotency_key,
    )
    if idempotency_key:
        # The receipt is always revalidated against PostgreSQL under the bill lock.
        background.add_task(cache_payment_receipt, payment.id, payment.receipt_number)
    return billing_service.present_payment(payment)


async def cache_payment_receipt(payment_id: str, receipt: str) -> None:
    from logging import getLogger

    from redis.exceptions import RedisError

    try:
        await put_json(f"bill:pay:idem:{payment_id}", {"receipt": receipt}, ttl=86400)
    except RedisError:
        getLogger(__name__).warning("Billing receipt cache is unavailable")


@router.post(
    "/bills/{bill_id}/refunds",
    response_model=RefundResponse,
    status_code=201,
    dependencies=[can_refund],
)
@router.post(
    "/bills/{bill_id}/refund",
    response_model=RefundResponse,
    status_code=201,
    dependencies=[can_refund],
)
async def refund_payment(
    bill_id: UUID,
    data: RefundInput,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> dict:
    require_billing_admin(user)
    return await billing_service.refund(db, str(bill_id), data, user["user_id"])


@router.post(
    "/bills/{bill_id}/items",
    response_model=BillResponse,
    status_code=201,
    dependencies=[can_update],
)
async def add_bill_item(
    bill_id: UUID,
    data: BillItemCreate,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.add_item(
        db,
        str(bill_id),
        data,
        user["user_id"],
        elevated=user["role"] in ADMIN_ROLES,
    )
    return (await billing_service.present_bills(db, [bill]))[0]


@router.put(
    "/bills/{bill_id}/items/{item_id}/pricing",
    response_model=BillResponse,
    dependencies=[can_update],
)
async def price_bill_item(
    bill_id: UUID,
    item_id: UUID,
    data: ChargePricing,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.price_item(db, str(bill_id), str(item_id), data, user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.put("/bills/{bill_id}/discount", response_model=BillResponse, dependencies=[can_update])
async def update_discount(
    bill_id: UUID,
    data: BillDiscount,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.set_discount(
        db,
        str(bill_id),
        data.amount,
        user["user_id"],
        elevated=user["role"] in ADMIN_ROLES,
    )
    return (await billing_service.present_bills(db, [bill]))[0]


@router.put("/bills/{bill_id}/payer-splits", response_model=BillResponse, dependencies=[can_update])
async def update_payers(
    bill_id: UUID,
    data: SplitUpdate,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.set_splits(db, str(bill_id), data.shares, user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.post("/bills/{bill_id}/cancel", response_model=BillResponse, dependencies=[can_update])
async def cancel_bill(
    bill_id: UUID,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> BillResponse:
    bill = await billing_service.cancel_bill(db, str(bill_id), user["user_id"])
    return (await billing_service.present_bills(db, [bill]))[0]


@router.get("/summary", response_model=BillSummary, dependencies=[can_read])
async def get_financial_summary(
    date_from: date | None = None,
    date_to: date | None = None,
    period: Literal["today", "monthly"] = "today",
    db=Depends(get_db),
) -> dict:
    return await billing_service.get_billing_summary(
        db, period=period, date_from=date_from, date_to=date_to
    )


@router.get("/tariffs", response_model=list[TariffResponse], dependencies=[can_read])
async def get_tariffs(db=Depends(get_db)) -> list[dict]:
    return await billing_service.list_tariffs(db)


@router.put("/tariffs", response_model=TariffResponse, dependencies=[can_update])
async def update_tariff(
    data: TariffInput, user=Depends(get_current_user), db=Depends(get_db)
) -> dict:
    require_billing_admin(user)
    return await billing_service.upsert_tariff(db, data, user["user_id"])


@router.get("/consultation-rate", response_model=ConsultationRateResponse, dependencies=[can_read])
async def get_consultation_rate(
    doctor_id: UUID | None = None,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> ConsultationRateResponse:
    require_billing_admin(user)
    return await billing_service.consultation_rate(db, doctor_id)


@router.put(
    "/consultation-rate", response_model=ConsultationRateResponse, dependencies=[can_update]
)
async def update_consultation_rate(
    data: ConsultationRateInput,
    user=Depends(get_current_user),
    db=Depends(get_db),
) -> ConsultationRateResponse:
    require_billing_admin(user)
    return await billing_service.set_consultation_rate(db, data, user["user_id"])


class NumberingSettings(BaseModel):
    invoice_prefix: str = Field(pattern=r"^[A-Z][A-Z0-9]{0,2}$")
    receipt_prefix: str = Field(max_length=8, pattern=r"^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*$")

    @field_validator("invoice_prefix", "receipt_prefix", mode="before")
    @classmethod
    def normalize(cls, value):
        return value.strip().upper() if isinstance(value, str) else value


@router.get("/numbering", dependencies=[can_read])
async def get_numbering(user=Depends(get_current_user), db=Depends(get_db)) -> NumberingSettings:
    require_billing_admin(user)
    row = (await db.execute(text("""
        SELECT invoice_prefix, receipt_prefix FROM public.hospitals
        WHERE id=public.hms_current_hospital_id()
    """))).mappings().one()
    return NumberingSettings.model_validate(row)


@router.put("/numbering", dependencies=[can_update])
async def set_numbering(data: NumberingSettings, user=Depends(get_current_user),
                        db=Depends(get_db)) -> NumberingSettings:
    require_billing_admin(user)
    old = (await db.execute(text("""
        SELECT id, invoice_prefix, receipt_prefix FROM public.hospitals
        WHERE id=public.hms_current_hospital_id() FOR UPDATE
    """))).mappings().one()
    await db.execute(text("""
        UPDATE public.hospitals SET invoice_prefix=:invoice_prefix, receipt_prefix=:receipt_prefix
        WHERE id=public.hms_current_hospital_id()
    """), data.model_dump())
    await billing_audit(db, user["user_id"], "HospitalNumbering", old["id"], {
        "previous": NumberingSettings.model_validate(old).model_dump(), "current": data.model_dump()
    })
    return data


@router.get("/upi-settings", response_model=UPISettings, dependencies=[can_read])
async def get_upi_settings(db=Depends(get_db)) -> UPISettings:
    vpa = await db.scalar(
        text("SELECT upi_vpa FROM public.hospitals WHERE id=public.hms_current_hospital_id()")
    )
    return UPISettings(upi_vpa=vpa)


@router.put("/upi-settings", response_model=UPISettings, dependencies=[can_update])
async def set_upi_settings(
    data: UPISettings, user=Depends(get_current_user), db=Depends(get_db)
) -> UPISettings:
    require_billing_admin(user)
    hospital = await db.scalar(
        text("""
        UPDATE public.hospitals SET upi_vpa=:vpa
        WHERE id=public.hms_current_hospital_id() RETURNING id
    """),
        {"vpa": data.upi_vpa},
    )
    if hospital is None:
        raise HTTPException(404, "Hospital not found")
    await billing_audit(
        db, user["user_id"], "HospitalUPI", hospital, {"configured": bool(data.upi_vpa)}
    )
    return data


@router.get("/bills/{bill_id}/upi-qr", dependencies=[can_read], response_class=Response)
async def upi_qr(bill_id: UUID, db=Depends(get_db)) -> Response:
    bill = await billing_service.get_bill(db, str(bill_id))
    vpa = (await get_upi_settings(db)).upi_vpa
    if not vpa or bill.payment_status not in {PaymentStatus.PENDING, PaymentStatus.PARTIAL}:
        raise HTTPException(404, "UPI QR is unavailable")
    balances = await billing_service.payer_balances(db, bill.id, bill.total_amount)
    due = next((row["balance_due"] for row in balances if row["payer"] == "SELF_PAY"), 0)
    if due <= 0 or any(item.ipd_unpriced for item in bill.items):
        raise HTTPException(404, "UPI QR is unavailable")
    query = urlencode({"pa": vpa, "am": f"{due:.2f}", "tn": bill.bill_number, "cu": "INR"})
    drawing = Drawing(200, 200)
    drawing.add(QrCodeWidget("upi://pay?" + query, barWidth=200, barHeight=200))
    return Response(
        renderSVG.drawToString(drawing),
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


@router.get("/bills/{bill_id}/pdf", dependencies=[can_read], response_class=Response)
async def invoice_pdf(
    bill_id: UUID,
    receipt_id: UUID | None = None,
    credit_id: UUID | None = None,
    user=Depends(get_current_user),
    db=Depends(get_db),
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
    context["header"] = await header_for(db, user["hospital_id"])
    filename = (
        credit["credit_note_number"]
        if credit
        else (receipt.receipt_number if receipt else document_label(bill.bill_number))
    )
    safe_filename = "".join(c for c in filename if c.isascii() and (c.isalnum() or c in "-_"))
    report = render_invoice(ledger, context, receipt, credit)
    await billing_audit(db, user["user_id"], "BillingPDF", bill_id, {}, AuditAction.EXPORT)
    return Response(
        report,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_filename or "invoice"}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/receipts", dependencies=[can_read])
async def receipts(
    date_from: date | None = None,
    date_to: date | None = None,
    payment_method: PaymentMethod | None = None,
    search: str | None = Query(None, max_length=150),
    pagination: PaginationParams = Depends(get_pagination),
    db=Depends(get_db),
):
    return await billing_service.list_bills(
        db,
        page=pagination.page,
        page_size=pagination.page_size,
        receipts=True,
        date_from=date_from,
        date_to=date_to,
        payment_method=payment_method,
        search=search,
    )


@router.get("/eod-summary", dependencies=[can_read])
async def eod_summary(day: date = Query(alias="date"), db=Depends(get_db)):
    return {"date": day, **await report(db, day, day, eod=True)}


@router.get("/analytics/summary", dependencies=[can_read])
async def analytics(
    date_from: date,
    date_to: date,
    interval: Literal["day", "week", "month"] = "day",
    user=Depends(get_current_user),
    db=Depends(get_db),
):
    require_billing_admin(user)
    return await report(db, date_from, date_to, interval)


def csv_cell(value):
    content = str(value if value is not None else "")
    return "'" + content if content.lstrip().startswith(("=", "+", "-", "@")) else content


@router.get("/export/csv", dependencies=[can_read])
async def export_csv(
    kind: Literal["invoices", "receipts"] = "invoices",
    date_from: date | None = None,
    date_to: date | None = None,
    doctor_id: UUID | None = None,
    bill_type: BillType | None = None,
    department: BillType | None = None,
    payment_status: PaymentStatus | Literal["OUTSTANDING"] | None = None,
    payment_method: PaymentMethod | None = None,
    patient_id: UUID | None = None,
    search: str | None = Query(None, max_length=150),
    user=Depends(get_current_user),
    db=Depends(get_db),
):
    stream = StringIO()
    writer = csv.writer(stream)
    fields = (
        (
            "receipt_number",
            "payment_date",
            "bill_number",
            "uhid",
            "bill_type",
            "payment_method",
            "transaction_reference",
            "amount",
        )
        if kind == "receipts"
        else (
            "bill_number",
            "created_at",
            "uhid",
            "bill_type",
            "payment_status",
            "subtotal",
            "discount_amount",
            "tax_amount",
            "total_amount",
            "paid_amount",
            "balance_due",
        )
    )
    writer.writerow(fields)
    rows = await billing_service.list_bills(
        db,
        receipts=kind == "receipts",
        date_from=date_from,
        date_to=date_to,
        payment_method=payment_method,
        search=search,
        payment_status=payment_status,
        doctor_id=doctor_id,
        department=bill_type or department,
        patient_id=str(patient_id) if patient_id else None,
        page_size=5001,
    )
    if rows["total"] > 5000:
        raise HTTPException(422, "Narrow the export to 5,000 records or fewer")
    for obj in rows["items"]:
        row = obj if isinstance(obj, dict) else obj.model_dump()
        writer.writerow(
            [
                csv_cell(
                    v.astimezone(IST).isoformat()
                    if isinstance(v, datetime)
                    else getattr(v, "value", v)
                )
                for v in (row.get(k) for k in fields)
            ]
        )
    await billing_audit(
        db,
        user["user_id"],
        "BillingCSV",
        user["hospital_id"],
        {"kind": kind, "count": rows["total"]},
        AuditAction.EXPORT,
    )
    return Response(
        "\ufeff" + stream.getvalue(),
        media_type="text/csv",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{kind}.csv"',
        },
    )
