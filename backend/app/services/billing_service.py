"""The tenant-scoped invoice, receipt, and credit ledger."""

import json
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException
from sqlalchemy import Select, exists, func, literal_column, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import AuditAction, get_audit_logger
from app.core.config import get_settings
from app.core.encryption import decrypt_field, encrypt_field, hash_field
from app.core.rbac import Role
from app.core.wasa_security import mask_identifier, mask_pii_text
from app.models.billing import (
    Bill,
    BillItem,
    BillItemType,
    BillType,
    Payment,
    PaymentMethod,
    PaymentStatus,
)
from app.models.encounter import Encounter
from app.models.ipd import Payer
from app.models.patient import Patient
from app.models.tenant import Hospital
from app.models.user import User
from app.schemas.billing import (
    BillCreate,
    BillItemCreate,
    BillResponse,
    ChargePricing,
    ConsultationRateInput,
    ConsultationRateResponse,
    PaymentCreate,
    PaymentResponse,
    RefundInput,
    TariffInput,
)
from app.services.departments import canonical
from app.services.finance import bounds, document_label

TENANT = text("public.hms_current_hospital_id()")
ZERO = Decimal("0.00")
CENT = Decimal("0.01")
TARIFF_ITEM_TYPES = {
    "OPD_CONSULT": BillItemType.CONSULTATION, "IPD_BED": BillItemType.BED_CHARGE,
    "LAB": BillItemType.LAB_TEST, "RADIOLOGY": BillItemType.RADIOLOGY,
    "PROCEDURE": BillItemType.PROCEDURE, "NURSING": BillItemType.NURSING,
    "CONSUMABLE": BillItemType.OTHER,
}
CATALOG_PRICE_SQL = {
    "TARIFF": """
        SELECT service_name AS name, unit_price AS price, gst_percentage AS rate,
               hsn_sac_code AS hsn, category::text, false AS inclusive
        FROM public.service_tariffs
        WHERE id=:id AND hospital_id=public.hms_current_hospital_id() AND is_active
    """,
    "LAB_TEST": """
        SELECT name,price,0::numeric AS rate,NULL AS hsn,'LAB' AS category,false AS inclusive
        FROM public.lab_tests
        WHERE id=:id AND hospital_id=public.hms_current_hospital_id() AND is_active AND NOT is_deleted
    """,
    "DRUG_BATCH": """
        SELECT d.name, CASE WHEN i.mrp>0 THEN i.mrp ELSE i.unit_price END AS price,
               i.gst_percentage AS rate,d.hsn_code AS hsn,'MEDICINE' AS category,i.mrp>0 AS inclusive
        FROM public.drug_inventory i JOIN public.drugs d ON d.id=i.drug_id
        WHERE i.id=:id AND i.hospital_id=public.hms_current_hospital_id() AND NOT i.is_deleted
            AND i.expiry_date>CURRENT_DATE AND i.quantity_in_stock>0 AND d.is_active AND NOT d.is_deleted
    """,
}


def enforce_discount(percent: Decimal, elevated: bool) -> None:
    if percent > 10 and not elevated:
        raise HTTPException(403, "Discounts above 10% require an administrator")


async def billing_audit(db, actor, entity, entity_id, values, action=AuditAction.UPDATE):
    await (await get_audit_logger()).log(
        db, user_id=actor, action=action, entity_type=entity, entity_id=str(entity_id),
        new_value=values,
    )


# Prefer the clinician assigned to the encounter after check-in.
INVOICE_DOCTORS = """
    SELECT b.id AS bill_id, COALESCE(e.doctor_id, a.doctor_id) AS doctor_id
    FROM public.bills b
    LEFT JOIN public.encounters e ON e.hospital_id=b.hospital_id AND e.id=b.encounter_id
    LEFT JOIN public.appointments a ON a.hospital_id=b.hospital_id AND a.bill_id=b.id
    WHERE b.hospital_id=public.hms_current_hospital_id() AND NOT b.is_deleted
"""


class BillingService:
    async def capture_opd_consultation(
        self, db: AsyncSession, encounter: Encounter, tariff: dict, price: Decimal,
        discount_percent: Decimal, actor: str,
    ) -> Bill:
        identifier = str(uuid4())
        bill = Bill(
            id=identifier, bill_number=await self.next_document(db, "INV"), encounter_id=encounter.id,
            reference_id=encounter.id, patient_id=encounter.patient_id, bill_type=BillType.OPD,
            created_by=actor,
        )
        db.add(bill)
        await db.flush()
        await db.execute(text("""
            SELECT public.rcm_post_service_charge(
                :bill,NULL,'encounters',:encounter,:code,'CONSULTATION','OPD',
                :name,:price,1,:tax,:hsn,false,:discount,:actor)
        """), {
            "bill": identifier, "encounter": encounter.id, "code": tariff["service_code"],
            "name": tariff["service_name"], "price": price, "tax": tariff["gst_percentage"],
            "hsn": tariff["hsn_sac_code"], "discount": discount_percent, "actor": actor,
        })
        await billing_audit(db, actor, "Bill", identifier, {}, AuditAction.CREATE)
        return await self.get_bill(db, identifier)

    async def lock_patient_encounter(self, db: AsyncSession, encounter_id: str, patient_id: str) -> None:
        if not await db.scalar(select(Encounter.id).where(
            Encounter.hospital_id == TENANT, Encounter.id == encounter_id,
            Encounter.patient_id == patient_id, Encounter.is_deleted.is_(False)
        ).with_for_update()):
            raise HTTPException(404, "Patient encounter not found")

    async def create_bill(
        self, db: AsyncSession, data: BillCreate, created_by: str, *, elevated: bool = False,
    ) -> Bill:
        patient_id = str(data.patient_id)
        if not await db.scalar(select(Patient.id).where(
            Patient.id == patient_id, Patient.hospital_id == TENANT, Patient.is_deleted.is_(False)
        )):
            raise HTTPException(404, "Patient not found")
        encounter_id = str(data.encounter_id) if data.encounter_id else None
        if encounter_id:
            await self.lock_patient_encounter(db, encounter_id, patient_id)
            if await self.managed_ipd_bill(db, encounter_id=encounter_id):
                raise HTTPException(409, "Use the existing inpatient ledger")
        if data.reference_id:
            await db.execute(text("""
                SELECT pg_advisory_xact_lock(hashtextextended(
                    public.hms_current_hospital_id()::text || ':bill:' || :reference,0))
            """), {"reference": str(data.reference_id)})
            prior = await db.scalar(select(Bill).where(
                Bill.reference_id == str(data.reference_id), Bill.hospital_id == TENANT
            ))
            if prior:
                if (prior.patient_id, prior.encounter_id, prior.bill_type) != (
                    patient_id, encounter_id, data.bill_type
                ):
                    raise HTTPException(409, "Bill reference already used")
                return await self.get_bill(db, prior.id)
        identifier = str(uuid4())
        bill = Bill(
            id=identifier, bill_number=await self.next_document(db, "INV"), encounter_id=encounter_id,
            reference_id=str(data.reference_id) if data.reference_id else None,
            patient_id=patient_id, bill_type=data.bill_type, notes=data.notes,
            created_by=created_by,
        )
        db.add(bill)
        await db.flush()
        for item in data.items:
            await self.post_service_charge(db, identifier, item, created_by, data.bill_type, elevated=elevated)
        if data.discount_amount:
            await self.set_discount(db, identifier, data.discount_amount, created_by, elevated=elevated)
        await billing_audit(db, created_by, "Bill", identifier, {}, AuditAction.CREATE)
        return await self.get_bill(db, identifier)

    async def get_bill(self, db: AsyncSession, bill_id: str, *, for_update: bool = False) -> Bill:
        if for_update:
            # Keep the same lock order as inpatient transfer, charge capture, and discharge.
            await db.execute(text("""
                SELECT a.id FROM public.admissions a JOIN public.ipd_cases c
                  ON (a.hospital_id,a.id)=(c.hospital_id,c.admission_id)
                WHERE c.bill_id=:bid AND c.hospital_id=public.hms_current_hospital_id()
                FOR UPDATE OF a
            """), {"bid": bill_id})
        query = (
            select(Bill)
            .options(
                selectinload(Bill.items.and_(BillItem.hospital_id == TENANT, BillItem.is_deleted.is_(False))),
                selectinload(Bill.payments.and_(Payment.hospital_id == TENANT, Payment.is_deleted.is_(False))),
            )
            .where(Bill.id == bill_id, Bill.hospital_id == TENANT, Bill.is_deleted.is_(False))
            .execution_options(populate_existing=True)
        )
        bill = await db.scalar(query.with_for_update() if for_update else query)
        if bill is None:
            raise HTTPException(404, "Bill not found")
        return bill

    async def invoice_doctors(self, db: AsyncSession) -> list[dict]:
        rows = await db.execute(text("""
            SELECT DISTINCT u.id, u.full_name, u.department
            FROM public.users u JOIN (""" + INVOICE_DOCTORS + """) v ON v.doctor_id=u.id
            WHERE u.hospital_id=public.hms_current_hospital_id()
            ORDER BY u.full_name, u.id
        """))
        return [dict(row) for row in rows.mappings()]

    async def list_bills(
        self, db: AsyncSession, page: int = 1, page_size: int = 20,
        patient_id: str | None = None, payment_status: PaymentStatus | str | None = None,
        department: BillType | None = None, search: str | None = None,
        date_from: date | None = None, date_to: date | None = None,
        payment_method: PaymentMethod | None = None, receipts: bool = False, doctor_id: UUID | None = None,
    ) -> dict:
        query: Select = select(Bill).where(Bill.hospital_id == TENANT, Bill.is_deleted.is_(False))
        start,stop=bounds(date_from,date_to)
        if receipts:
            query=select(Bill,Payment).join(Payment,Payment.bill_id==Bill.id).where(
                Bill.hospital_id==TENANT, Payment.hospital_id==TENANT,
                Bill.is_deleted.is_(False),Payment.is_deleted.is_(False))
        if doctor_id:
            query = query.where(text(
                "bills.id IN (SELECT bill_id FROM (" + INVOICE_DOCTORS + ") v WHERE v.doctor_id=:filter_doctor)"
            ).bindparams(filter_doctor=doctor_id))
        stamp=Payment.payment_date if receipts else Bill.created_at
        if start: query=query.where(stamp>=start)
        if stop: query=query.where(stamp<stop)
        payment_match=[Payment.bill_id==Bill.id,Payment.hospital_id==TENANT,Payment.is_deleted.is_(False)]
        if payment_method:
            payment_match.append(Payment.payment_method==payment_method)
            query=query.where(Payment.payment_method==payment_method if receipts else exists().where(*payment_match))
        if patient_id:
            query = query.where(Bill.patient_id == patient_id)
        if payment_status == "OUTSTANDING":
            query = query.where(
                Bill.payment_status.in_([PaymentStatus.PENDING, PaymentStatus.PARTIAL]),
                text("""bills.total_amount >
                    COALESCE((SELECT SUM(p.amount) FROM public.payments p
                        WHERE p.bill_id=bills.id AND p.hospital_id=bills.hospital_id
                        AND NOT p.is_deleted),0)
                    - COALESCE((SELECT SUM(r.amount) FROM public.bill_refunds r
                        WHERE r.bill_id=bills.id AND r.hospital_id=bills.hospital_id),0)"""),
            )
        elif payment_status:
            query = query.where(Bill.payment_status == payment_status)
        if department:
            query = query.where(or_(
                Bill.bill_type == department,
                exists().where(
                    BillItem.bill_id == Bill.id, BillItem.hospital_id == Bill.hospital_id,
                    BillItem.rcm_department == department.value, BillItem.is_deleted.is_(False),
                ),
            ))
        if search:
            search = search.strip()
            uh_search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            number_match=Payment.receipt_number.icontains(search,autoescape=True)
            query = query.where(or_(Bill.bill_number.icontains(search,autoescape=True),
                ("Legacy-"+func.left(func.md5(Bill.bill_number),12)).ilike("%"+uh_search+"%") & Bill.bill_number.op("~")("^(BILL|IPD)-[a-fA-F0-9-]{36}$"),
                number_match if receipts else exists().where(*payment_match,number_match),
                exists().correlate(Bill).where(
                Patient.id == Bill.patient_id, Patient.hospital_id == Bill.hospital_id,
                Patient.is_deleted.is_(False),
                or_(Patient.registration_number.ilike(f"%{uh_search}%", escape="\\"),
                    Patient.name_search_hash == hash_field(search)),
            )))
        total = await db.scalar(select(func.count()).select_from(query.subquery()))
        if receipts:
            rows=(await db.execute(query.add_columns(Patient.registration_number).join_from(Bill,Patient,
                (Patient.id==Bill.patient_id)&(Patient.hospital_id==Bill.hospital_id))
                .order_by(Payment.payment_date.desc(),Payment.id.desc())
                .offset((page-1)*page_size).limit(page_size))).all()
            return {"items": [dict(**self.present_payment(p).model_dump(),bill_number=document_label(b.bill_number),
                uhid=uhid,bill_type=b.bill_type.value) for b,p,uhid in rows],"total": total or 0,"page": page,"page_size": page_size}
        result = await db.scalars(
            query.options(
                selectinload(Bill.items.and_(BillItem.hospital_id == TENANT, BillItem.is_deleted.is_(False))),
                selectinload(Bill.payments.and_(Payment.hospital_id == TENANT, Payment.is_deleted.is_(False))),
            ).order_by(Bill.created_at.desc(), Bill.id.desc()).offset((page-1)*page_size).limit(page_size)
        )
        return {"items": await self.present_bills(db, list(result)), "total": total or 0,
                "page": page, "page_size": page_size}

    async def present_bills(self, db: AsyncSession, bills: list[Bill]) -> list[BillResponse]:
        if not bills:
            return []
        patients = {row.id: row for row in (await db.execute(select(
            Patient.id, Patient.first_name, Patient.last_name, Patient.registration_number,
        ).where(Patient.hospital_id == TENANT, Patient.id.in_({b.patient_id for b in bills})))).all()}
        refund_rows = (await db.execute(text("""
            SELECT bill_id::text AS bill_id, sum(amount) AS refunded FROM public.bill_refunds
            WHERE hospital_id=public.hms_current_hospital_id() AND bill_id=ANY(CAST(:ids AS uuid[]))
            GROUP BY bill_id
        """), {"ids": [b.id for b in bills]})).mappings()
        visit_rows = (await db.execute(text("""
            SELECT b.id::text AS bid,COALESCE(a.slot_start,e.check_in_time,e.appointment_time,e.created_at) AS visit_at,
                   (e.check_in_time IS NOT NULL AND e.encounter_type='OPD' AND NOT e.is_deleted
                    AND e.patient_id=b.patient_id AND e.status IN ('CHECKED_IN','IN_PROGRESS','COMPLETED')) AS card_ready,
                   u.full_name AS visit_doctor,COALESCE(e.department,d.name) AS visit_department
            FROM public.bills b
            LEFT JOIN public.appointments a ON (a.hospital_id,a.bill_id)=(b.hospital_id,b.id)
            LEFT JOIN public.encounters e ON (e.hospital_id,e.id)=(b.hospital_id,b.encounter_id)
            LEFT JOIN public.users u ON (u.hospital_id,u.id)=(b.hospital_id,COALESCE(e.doctor_id,a.doctor_id))
            LEFT JOIN public.departments d ON (d.hospital_id,d.id)=(a.hospital_id,a.department_id)
            WHERE b.hospital_id=public.hms_current_hospital_id() AND b.id=ANY(CAST(:ids AS uuid[]))
        """), {"ids": [b.id for b in bills]})).mappings()
        visits = {r["bid"]: {k: r[k] for k in ("visit_at", "visit_doctor", "visit_department", "card_ready")}
                  for r in visit_rows}
        refunded = {row["bill_id"]: row["refunded"] for row in refund_rows}
        result = []
        for bill in bills:
            patient = patients.get(bill.patient_id)
            paid = sum((Decimal(p.amount) for p in bill.payments), ZERO) - refunded.get(bill.id, ZERO)
            result.append(BillResponse.model_validate(bill).model_copy(update={
                "bill_number":document_label(bill.bill_number),
                **visits.get(str(bill.id), {}),
                "paid_amount": paid,
                "balance_due": ZERO if bill.payment_status == PaymentStatus.CANCELLED
                else max(ZERO, bill.total_amount - paid),
                "has_unpriced_items": any(item.ipd_unpriced for item in bill.items),
                "patient_name": f"{patient.first_name} {patient.last_name}" if patient else None,
                "uhid": patient.registration_number if patient else None,
            }))
        return result

    async def detail(self, db: AsyncSession, bill: Bill) -> dict:
        refunds = await db.execute(text("""
            SELECT id,payment_id,amount,credit_amount,refund_method,refunded_at,credit_note_number
            FROM public.bill_refunds WHERE hospital_id=public.hms_current_hospital_id()
              AND bill_id=:bid ORDER BY refunded_at,id
        """), {"bid": bill.id})
        policy = await db.scalar(select(Patient.insurance_info).where(
            Patient.id == bill.patient_id, Patient.hospital_id == TENANT, Patient.is_deleted.is_(False)
        ))
        coverage = None
        if policy:
            coverage = {key: policy.get(key) for key in ("insurer_name", "tpa_name", "valid_until")}
            coverage["policy_number_masked"] = (
                mask_identifier(policy["policy_number"]) if policy.get("policy_number") else None
            )
        return {
            "bill": (await self.present_bills(db, [bill]))[0],
            "payments": [self.present_payment(p) for p in bill.payments],
            "refunds": [dict(row) for row in refunds.mappings()],
            "payers": await self.payer_balances(
                db, bill.id, bill.total_amount, cancelled=bill.payment_status == PaymentStatus.CANCELLED
            ),
            "patient_coverage": coverage,
            "estimated_unposted_stay": await self.estimate_open_stay(db, bill.id)
            if bill.bill_type == BillType.IPD else ZERO,
        }

    async def estimate_open_stay(self, db: AsyncSession, bill_id) -> Decimal:
        lines = await self.open_stay_lines(db, bill_id)
        return sum((line["total"] for line in lines), ZERO)

    async def open_stay_lines(self, db: AsyncSession, bill_id, as_of: datetime | None = None) -> list[dict]:
        result = await db.execute(text("""
            SELECT rate.code, a.base, coverage.included,
              CASE WHEN coverage.included THEN 0 ELSE a.tax END AS gst,
              CASE WHEN coverage.included THEN 0 ELSE a.total END AS total
            FROM public.ipd_cases c
            JOIN public.ipd_bed_stays s USING(hospital_id,admission_id)
            CROSS JOIN LATERAL (VALUES ('BED_CHARGE',s.bed_daily),('NURSING',s.nursing_daily))
                AS rate(code,daily)
            LEFT JOIN public.service_tariffs t ON t.hospital_id=s.hospital_id
                AND t.service_code=rate.code AND t.is_active
            CROSS JOIN LATERAL public.rcm_line_amounts(1,
              round(rate.daily*greatest(extract(epoch FROM
                coalesce(CAST(:clock AS timestamptz),statement_timestamp())-s.started_at),0)/86400,2),
              0,coalesce(t.gst_percentage,0),false) a
            CROSS JOIN LATERAL (SELECT EXISTS (
                SELECT 1 FROM public.ipd_case_packages cp JOIN public.package_inclusions pi
                ON (pi.hospital_id,pi.package_id)=(cp.hospital_id,cp.package_id)
                WHERE (cp.hospital_id,cp.admission_id)=(s.hospital_id,s.admission_id)
                  AND pi.charge_code=rate.code) AS included) coverage
            WHERE c.hospital_id=public.hms_current_hospital_id() AND c.bill_id=:bid AND s.ended_at IS NULL
            ORDER BY rate.code
        """), {"bid": bill_id, "clock": as_of})
        return [dict(row) for row in result.mappings()]

    @staticmethod
    def present_payment(payment: Payment) -> PaymentResponse:
        reference = payment.transaction_reference
        if reference and reference.startswith(("v1:", "gAAAA")):
            reference = decrypt_field(reference)
        return PaymentResponse(
            id=UUID(payment.id), bill_id=payment.bill_id, amount=payment.amount,
            payment_method=payment.payment_method, payment_date=payment.payment_date,
            receipt_number=document_label(payment.receipt_number),
            transaction_reference=mask_identifier(reference) if reference else None,
            notes=mask_pii_text(payment.notes) if payment.notes else None,
            payer=Payer(payment.ipd_payer) if payment.ipd_payer else None,
        )

    async def post_service_charge(
        self, db: AsyncSession, bill_id: str, data: BillItemCreate, actor: str,
        default_department: BillType, *, elevated: bool = False,
    ) -> str:
        enforce_discount(data.discount_percent, elevated)
        price, rate, hsn = data.unit_price, data.tax_percent, data.hsn_sac_code
        kind, label, inclusive = data.item_type, data.description, False
        source = f"MANUAL:{kind.value}"
        if data.catalog_type:
            catalog = (await db.execute(
                text(CATALOG_PRICE_SQL[data.catalog_type]), {"id": data.catalog_id}
            )).mappings().one_or_none()
            if catalog is None:
                raise HTTPException(404, "Catalog price is unavailable")
            price, rate, hsn = catalog["price"], catalog["rate"], catalog["hsn"]
            kind = TARIFF_ITEM_TYPES.get(catalog["category"], BillItemType.MEDICINE)
            label, inclusive = catalog["name"], catalog["inclusive"]
            source = f"CATALOG:{data.catalog_type}"
        if price * data.quantity * (1 + rate / 100) >= 100_000_000:
            raise HTTPException(422, "Charge exceeds the invoice line limit")
        item_id = str(await db.scalar(text("""
            SELECT public.rcm_post_service_charge(:bill,NULL,:source,:reference,NULL,
                CAST(:kind AS public.bill_item_type_enum),:department,:description,
                :price,:quantity,:rate,:hsn,:inclusive,:discount,:actor)
        """), {
            "bill": bill_id, "source": source,
            "reference": data.reference_id or uuid4(), "kind": kind.value,
            "department": (data.department or default_department).value,
            "description": mask_pii_text(label), "price": price,
            "quantity": data.quantity, "rate": rate, "hsn": hsn, "inclusive": inclusive,
            "discount": data.discount_percent, "actor": actor,
        }))
        if data.discount_percent:
            await billing_audit(db, actor, "BillItemDiscount", item_id, {"percent": str(data.discount_percent)})
        return item_id

    async def add_item(
        self, db: AsyncSession, bill_id: str, data: BillItemCreate, actor: str, *, elevated: bool = False,
    ) -> Bill:
        bill = await self.get_bill(db, bill_id, for_update=True)
        await self.require_editable(db, bill)
        await self.post_service_charge(db, bill.id, data, actor, bill.bill_type, elevated=elevated)
        return await self.get_bill(db, bill.id)

    async def require_editable(self, db: AsyncSession, bill: Bill, *, pricing: bool = False) -> None:
        if bill.rcm_legacy_total is not None:
            raise HTTPException(409, "Use a supplementary invoice for changes to a historical bill")
        if (bill.payments and not pricing) or bill.payment_status in {
            PaymentStatus.PAID, PaymentStatus.CANCELLED, PaymentStatus.REFUNDED
        }:
            raise HTTPException(409, "Charges and discounts are fixed once payments are received")
        closed = await db.scalar(text("""
            SELECT EXISTS(SELECT FROM public.ipd_cases WHERE bill_id=:bid
              AND hospital_id=public.hms_current_hospital_id() AND billing_stopped_at IS NOT NULL)
        """), {"bid": bill.id})
        if closed:
            raise HTTPException(409, "Reopen the inpatient ledger before editing charges")

    async def set_discount(
        self, db: AsyncSession, bill_id: str, amount: Decimal, actor: str, *, elevated: bool = False,
    ) -> Bill:
        bill = await self.get_bill(db, bill_id, for_update=True)
        await self.require_editable(db, bill)
        if amount and (bill.tax_amount > 0 or amount > bill.total_amount + bill.rcm_adjustment):
            raise HTTPException(422, "Use line discounts on GST invoices. Discount cannot exceed charges.")
        if amount and bill.subtotal:
            total_discount = amount + bill.discount_amount - bill.rcm_adjustment
            enforce_discount(total_discount * 100 / bill.subtotal, elevated)
        bill.rcm_adjustment = amount
        await db.flush()
        await self.refresh(db, bill_id)
        await billing_audit(db, actor, "BillDiscount", bill_id, {"amount": str(amount)})
        return await self.get_bill(db, bill_id)

    async def price_item(
        self, db: AsyncSession, bill_id: str, item_id: str, data: ChargePricing, actor: str,
    ) -> Bill:
        bill = await self.get_bill(db, bill_id, for_update=True)
        await self.require_editable(db, bill, pricing=True)
        changed = await db.scalar(text("""
            UPDATE public.bill_items i SET unit_price=:price,tax_percent=:rate,hsn_sac_code=:hsn,
              ipd_unpriced=false, total=(SELECT total FROM public.rcm_line_amounts(
                i.quantity,:price,i.discount_percent,:rate,i.tax_inclusive)), updated_at=now()
            WHERE i.hospital_id=public.hms_current_hospital_id() AND i.bill_id=:bid AND i.id=:iid
              AND NOT i.is_deleted AND i.ipd_unpriced RETURNING i.id
        """), {"price": data.unit_price, "rate": data.gst_percentage, "hsn": data.hsn_sac_code,
               "bid": bill_id, "iid": item_id})
        if not changed:
            raise HTTPException(404, "Unpriced charge not found")
        await self.refresh(db, bill_id)
        await billing_audit(db, actor, "BillItemPricing", item_id, {"unit_price": str(data.unit_price)})
        return await self.get_bill(db, bill_id)

    @staticmethod
    async def next_document(db: AsyncSession, prefix: str) -> str:
        if prefix in ("INV","RCP"):
            return str(await db.scalar(text("SELECT public.hms_billing_number(:prefix)"), {"prefix": prefix}))
        return str(await db.scalar(text("SELECT public.rcm_next_document(:prefix)"), {"prefix": prefix}))

    @staticmethod
    async def refresh(db: AsyncSession, bill_id: str) -> None:
        await db.execute(text("SELECT public.rcm_refresh_bill(:bid)"), {"bid": bill_id})

    async def payer_balances(
        self, db: AsyncSession, bill_id, total: Decimal, *, cancelled: bool = False
    ) -> list[dict]:
        rows = (await db.execute(text("""
            WITH splits AS (
              SELECT payer,share_bps FROM public.bill_payer_splits
              WHERE bill_id=:bid AND hospital_id=public.hms_current_hospital_id()
            ), allocations AS (
              SELECT * FROM splits
              UNION ALL SELECT 'SELF_PAY',10000 WHERE NOT EXISTS(SELECT FROM splits)
            ), paid AS (
              SELECT coalesce(p.ipd_payer,'SELF_PAY') AS payer,
                sum(p.amount-coalesce(r.cash,0)) AS received,sum(coalesce(r.credit,0)) AS credit
              FROM public.payments p LEFT JOIN LATERAL (
                SELECT sum(amount) AS cash,sum(credit_amount) AS credit FROM public.bill_refunds r
                WHERE r.hospital_id=p.hospital_id AND r.bill_id=p.bill_id AND r.payment_id=p.id
              ) r ON true
              WHERE p.bill_id=:bid AND p.hospital_id=public.hms_current_hospital_id() AND NOT p.is_deleted
              GROUP BY 1
            )
            SELECT s.payer,s.share_bps,coalesce(p.received,0) AS paid,coalesce(p.credit,0) AS credit
            FROM allocations s LEFT JOIN paid p USING(payer)
            ORDER BY s.share_bps DESC,s.payer
        """), {"bid": bill_id})).mappings()
        balances = [dict(row) for row in rows]
        original_total = total + sum((row["credit"] for row in balances), ZERO)
        for row in balances:
            row["allocated"] = (original_total * row["share_bps"] / 10000).quantize(
                CENT, rounding=ROUND_DOWN
            )
        if balances:
            balances[0]["allocated"] += original_total - sum(row["allocated"] for row in balances)
        for row in balances:
            row["allocated"] -= row.pop("credit")
            # Cancellation preserves the original split but releases every payer's obligation.
            row["balance_due"] = ZERO if cancelled else max(ZERO, row["allocated"] - row["paid"])
        return balances

    async def set_splits(self, db: AsyncSession, bill_id: str, shares: dict, actor: str) -> Bill:
        bill = await self.get_bill(db, bill_id, for_update=True)
        # A settled stay may still be allocated while there are no receipts.
        if bill.payments or bill.payment_status == PaymentStatus.CANCELLED:
            raise HTTPException(409, "Payer shares are fixed once payments are received")
        for payer in Payer:
            await db.execute(text("""
                INSERT INTO public.bill_payer_splits(bill_id,payer,share_bps) VALUES(:bid,:payer,:share)
                ON CONFLICT(bill_id,payer) DO UPDATE SET share_bps=excluded.share_bps
            """), {"bid": bill_id, "payer": payer.value, "share": shares.get(payer, 0)})
        await self.refresh(db, bill_id)
        await billing_audit(db, actor, "BillPayerSplit", bill_id, {"shares": shares})
        return await self.get_bill(db, bill_id)

    async def record_payment(
        self, db: AsyncSession, data: PaymentCreate, received_by: str, *, idempotency_key: str | None = None,
        from_advance: bool = False,
    ) -> Payment:
        if (data.payment_method == PaymentMethod.ADVANCE) != from_advance:
            raise HTTPException(422, "Apply credit through the IPD advance ledger")
        bill = await self.get_bill(db, str(data.bill_id), for_update=True)
        payment_id = str(data.payment_id or uuid4())
        digest = None
        if idempotency_key:
            payment_id = str(uuid5(NAMESPACE_URL, f"hms:payment:{bill.hospital_id}:{bill.id}:{idempotency_key}"))
            payload = [str(data.amount.quantize(CENT)), data.payment_method.value, data.payer.value,
                       data.transaction_reference, data.notes]
            # Keep the replay comparison stable across signing-key rotation.
            from hashlib import sha256
            digest = sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
        for prior in bill.payments:
            if prior.id == payment_id:
                if digest is not None and prior.idempotency_digest != digest:
                    raise HTTPException(409, "Idempotency key already used with different details")
                if (prior.amount, prior.payment_method, prior.ipd_payer or Payer.SELF_PAY) != (
                    data.amount, data.payment_method, data.payer
                ):
                    raise HTTPException(409, "Payment ID already used with different details")
                return prior
        if bill.payment_status in {PaymentStatus.CANCELLED, PaymentStatus.REFUNDED}:
            raise HTTPException(409, "The invoice is closed")
        if any(item.ipd_unpriced for item in bill.items):
            raise HTTPException(409, "Price every captured charge before receiving payment")
        balances = await self.payer_balances(db, bill.id, bill.total_amount)
        due = next((r["balance_due"] for r in balances if r["payer"] == data.payer), ZERO)
        if data.amount > due:
            raise HTTPException(409, "Payment exceeds the selected payer's balance")
        receipt = await self.next_document(db, "RCP")
        payment = Payment(
            id=payment_id, bill_id=bill.id, amount=data.amount, payment_method=data.payment_method,
            transaction_reference=encrypt_field(data.transaction_reference) if data.transaction_reference else None,
            payment_date=datetime.now(UTC), received_by=received_by, receipt_number=receipt,
            notes=mask_pii_text(data.notes) if data.notes else None, ipd_payer=data.payer.value,
            idempotency_digest=digest,
        )
        db.add(payment)
        await db.flush()
        await self.refresh(db, bill.id)
        await billing_audit(db, received_by, "Payment", payment.id, {
            "receipt": receipt, "amount": str(data.amount), "payer": data.payer.value,
        }, AuditAction.CREATE)
        return payment

    async def refund(self, db: AsyncSession, bill_id: str, data: RefundInput, actor: str) -> dict:
        bill = await self.get_bill(db, bill_id, for_update=True)
        payment = next((p for p in bill.payments if p.id == str(data.payment_id)), None)
        if payment is None:
            raise HTTPException(404, "Receipt not found on this bill")
        if data.refund_method == PaymentMethod.ADVANCE or payment.payment_method == PaymentMethod.ADVANCE:
            raise HTTPException(409, "An advance application cannot be refunded as a cash payment")
        key = data.refund_id or uuid4()
        credit = data.amount if data.issue_credit else ZERO
        prior = (await db.execute(text("""
            SELECT id,payment_id,amount,credit_amount,refund_method,refunded_at,credit_note_number
            FROM public.bill_refunds WHERE id=:id AND bill_id=:bid
              AND hospital_id=public.hms_current_hospital_id()
        """), {"id": key, "bid": bill.id})).mappings().one_or_none()
        if prior:
            if (prior["payment_id"], prior["amount"], prior["credit_amount"], prior["refund_method"]) != (
                data.payment_id, data.amount, credit, data.refund_method
            ):
                raise HTTPException(409, "Refund ID already used with different details")
            return dict(prior)
        if not data.issue_credit and await db.scalar(text("""
            SELECT EXISTS(SELECT FROM public.ipd_discharges d JOIN public.ipd_cases c
              USING(hospital_id,admission_id) WHERE c.bill_id=:bid
                AND c.hospital_id=public.hms_current_hospital_id() AND d.billing_cleared)
        """), {"bid": bill.id}):
            raise HTTPException(409, "A discharged stay requires a matching invoice credit")
        refunded = await db.scalar(text("""
            SELECT coalesce(sum(amount),0) FROM public.bill_refunds
            WHERE hospital_id=public.hms_current_hospital_id() AND bill_id=:bid AND payment_id=:pid
        """), {"bid": bill_id, "pid": payment.id})
        if data.amount > payment.amount - refunded or credit > bill.total_amount:
            raise HTTPException(409, "Refund or credit exceeds the refundable balance")
        note = await self.next_document(db, "CN")
        refund = (await db.execute(text("""
            INSERT INTO public.bill_refunds(id,bill_id,payment_id,amount,credit_amount,reason,
                refund_method,refunded_by,credit_note_number)
            VALUES(:id,:bid,:pid,:amount,:credit,:reason,CAST(:method AS public.payment_method_enum),:actor,:number)
            RETURNING id,payment_id,amount,credit_amount,refund_method,refunded_at,credit_note_number
        """), {"id": key, "bid": bill.id, "pid": payment.id, "amount": data.amount, "credit": credit,
               "reason": encrypt_field(data.reason), "method": data.refund_method.value,
               "actor": actor, "number": note})).mappings().one()
        await self.refresh(db, bill.id)
        await billing_audit(db, actor, "BillRefund", key, {
            "amount": str(data.amount), "credit": str(credit), "credit_note": note,
        }, AuditAction.CREATE)
        return dict(refund)

    async def cancel_bill(self, db: AsyncSession, bill_id: str, actor: str) -> Bill:
        bill = await self.get_bill(db, bill_id, for_update=True)
        if await self.managed_ipd_bill(db, bill_id=bill_id):
            raise HTTPException(409, "An inpatient ledger cannot be cancelled here")
        if bill.payments:
            raise HTTPException(409, "Issue a refund and credit for a bill with payment history")
        if bill.payment_status != PaymentStatus.CANCELLED:
            bill.payment_status = PaymentStatus.CANCELLED
            await db.flush()
            await billing_audit(db, actor, "BillCancellation", bill_id, {})
        return bill

    @staticmethod
    async def managed_ipd_bill(db: AsyncSession, bill_id=None, encounter_id=None) -> bool:
        return bool(await db.scalar(text("""
            SELECT EXISTS(SELECT FROM public.ipd_cases c JOIN public.bills b
              ON (b.hospital_id,b.id)=(c.hospital_id,c.bill_id)
            WHERE c.hospital_id=public.hms_current_hospital_id()
              AND (c.bill_id=CAST(:bill AS uuid) OR b.encounter_id=CAST(:encounter AS uuid)))
        """), {"bill": bill_id, "encounter": encounter_id}))

    async def list_tariffs(self, db: AsyncSession) -> list[dict]:
        result = await db.execute(text("""
            SELECT id,service_code,service_name,category,unit_price,gst_percentage,hsn_sac_code,is_active
            FROM public.service_tariffs WHERE hospital_id=public.hms_current_hospital_id()
            ORDER BY category,service_code
        """))
        return [dict(row) for row in result.mappings()]

    async def consultation_rate_codes(self, db: AsyncSession, doctor_id: UUID | None) -> dict[str, str]:
        codes = {}
        if doctor_id:
            doctor = (await db.execute(select(User.id, User.department).where(
                User.id == str(doctor_id), User.hospital_id == TENANT, User.role == Role.DOCTOR,
                User.is_active.is_(True), User.is_deleted.is_(False),
            ))).one_or_none()
            if doctor is None:
                raise HTTPException(404, "Active doctor not found")
            department = canonical(doctor.department)
            codes[f"OPD:DOCTOR:{str(doctor_id).upper()}"] = "DOCTOR"
            if department:
                codes[f"OPD:DEPARTMENT:{department.upper()}"] = "DEPARTMENT"
        # Keep the same precedence as the walk-in consultation billing trigger.
        codes["OPD:CONSULTATION"] = "HOSPITAL"
        return codes

    async def consultation_rate(self, db: AsyncSession, doctor_id: UUID | None) -> ConsultationRateResponse:
        codes = await self.consultation_rate_codes(db, doctor_id)
        result = await db.execute(text("""
            SELECT id,service_code,service_name,category,unit_price,gst_percentage,hsn_sac_code,is_active
            FROM public.service_tariffs
            WHERE hospital_id=public.hms_current_hospital_id() AND service_code=ANY(CAST(:codes AS varchar[]))
        """), {"codes": list(codes)})
        tariffs = {row["service_code"]: dict(row) for row in result.mappings()}
        active_code = next((code for code in codes if code in tariffs and tariffs[code]["is_active"]), None)
        return ConsultationRateResponse.model_validate({
            "configured": tariffs.get(next(iter(codes))),
            "effective": tariffs.get(active_code) if active_code else None,
            "effective_scope": codes.get(active_code) if active_code else None,
        })

    async def set_consultation_rate(
        self, db: AsyncSession, data: ConsultationRateInput, actor: str,
    ) -> ConsultationRateResponse:
        codes = await self.consultation_rate_codes(db, data.doctor_id)
        await self.upsert_tariff(db, TariffInput.model_validate({
            **data.model_dump(exclude={"doctor_id"}),
            "service_code": next(iter(codes)), "service_name": "OPD consultation", "category": "OPD_CONSULT",
        }), actor)
        return await self.consultation_rate(db, data.doctor_id)

    async def upsert_tariff(self, db: AsyncSession, data: TariffInput, actor: str) -> dict:
        values = data.model_dump()
        values["service_code"] = data.service_code.upper()
        row = (await db.execute(text("""
            INSERT INTO public.service_tariffs(service_code,service_name,category,unit_price,
              gst_percentage,hsn_sac_code,is_active)
            VALUES(:service_code,:service_name,:category,:unit_price,:gst_percentage,:hsn_sac_code,:is_active)
            ON CONFLICT(hospital_id,service_code) DO UPDATE SET service_name=excluded.service_name,
              category=excluded.category,unit_price=excluded.unit_price,gst_percentage=excluded.gst_percentage,
              hsn_sac_code=excluded.hsn_sac_code,is_active=excluded.is_active,updated_at=now()
            RETURNING id,service_code,service_name,category,unit_price,gst_percentage,hsn_sac_code,is_active
        """), values)).mappings().one()
        await billing_audit(db, actor, "ServiceTariff", row["id"], {
            "code": row["service_code"], "unit_price": str(row["unit_price"]), "active": row["is_active"],
        })
        return dict(row)

    async def get_billing_summary(self, db: AsyncSession, period: str = "today", date_from:date|None=None,date_to:date|None=None) -> dict:
        moment = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        if period == "monthly":
            start = start.replace(day=1)
        lower,upper=bounds(date_from,date_to)
        start=lower or start
        end=upper or moment+timedelta(days=1)
        row = (await db.execute(text("""
            WITH ledger AS (
              SELECT b.*, coalesce(p.amount,0)-coalesce(r.amount,0) AS paid,
                coalesce(t.balance,0) AS tpa_due
              FROM public.bills b
              LEFT JOIN LATERAL (
                SELECT sum(amount) AS amount FROM public.payments
                WHERE bill_id=b.id AND hospital_id=b.hospital_id AND NOT is_deleted
              ) p ON true
              LEFT JOIN LATERAL (
                SELECT sum(amount) AS amount FROM public.bill_refunds WHERE bill_id=b.id
                  AND hospital_id=b.hospital_id
              ) r ON true
              LEFT JOIN LATERAL (
                SELECT greatest(round((b.total_amount+coalesce(all_credits.amount,0))*s.share_bps/10000,2)
                  -coalesce(payer.amount,0)-coalesce(payer_returns.credits,0)+coalesce(payer_returns.cash,0),0) AS balance
                FROM public.bill_payer_splits s
                CROSS JOIN LATERAL (
                  SELECT sum(amount) AS amount FROM public.payments WHERE bill_id=b.id
                    AND hospital_id=b.hospital_id AND ipd_payer='INSURANCE_TPA' AND NOT is_deleted
                ) payer
                CROSS JOIN LATERAL (
                  SELECT sum(rf.amount) AS cash,sum(rf.credit_amount) AS credits FROM public.bill_refunds rf
                  JOIN public.payments pp ON pp.id=rf.payment_id AND pp.hospital_id=rf.hospital_id
                  WHERE rf.bill_id=b.id AND rf.hospital_id=b.hospital_id AND pp.ipd_payer='INSURANCE_TPA'
                ) payer_returns
                CROSS JOIN LATERAL (
                  SELECT sum(credit_amount) AS amount FROM public.bill_refunds
                  WHERE bill_id=b.id AND hospital_id=b.hospital_id
                ) all_credits
                WHERE s.bill_id=b.id AND s.hospital_id=b.hospital_id AND s.payer='INSURANCE_TPA'
              ) t ON true
              WHERE b.hospital_id=public.hms_current_hospital_id() AND NOT b.is_deleted
                AND (NOT :bounded OR (b.created_at>=:start AND b.created_at<:end))
            )
            SELECT count(*) AS total_bills,coalesce(sum(total_amount),0) AS total_amount,
              coalesce(sum(greatest(total_amount-paid,0)) FILTER (WHERE payment_status IN ('PENDING','PARTIAL')),0)
                AS total_pending,
              coalesce(sum(total_amount) FILTER (WHERE payment_status='CANCELLED'),0) AS total_cancelled,
              (
                SELECT coalesce(sum(amount),0) FROM public.payments
                WHERE hospital_id=public.hms_current_hospital_id() AND payment_date>=:start AND payment_date<:end AND NOT is_deleted AND payment_method::text <> 'ADVANCE'
              ) - (
                SELECT coalesce(sum(amount),0) FROM public.bill_refunds
                WHERE hospital_id=public.hms_current_hospital_id() AND refunded_at>=:start AND refunded_at<:end
              ) AS total_collected,
              count(*) FILTER (WHERE EXISTS (
                SELECT FROM public.ipd_cases c JOIN public.admissions a ON (c.hospital_id,c.admission_id)=(a.hospital_id,a.id)
                WHERE c.hospital_id=ledger.hospital_id AND c.bill_id=ledger.id AND a.status='ADMITTED'
              )) AS active_ipd_bills,
              coalesce(sum(tpa_due) FILTER (WHERE payment_status IN ('PENDING','PARTIAL')),0) AS insurance_pending
            FROM ledger
        """), {"start":start,"end":end,"bounded":bool(lower or upper)})).mappings().one()
        return dict(row, period=period)

    async def invoice_context(self, db: AsyncSession, bill: Bill) -> dict:
        identity = (await db.execute(select(
            Hospital.name, Patient.abha_id,Patient.date_of_birth,Patient.gender,
            literal_column("hospitals.invoice_address").label("invoice_address"),literal_column("hospitals.invoice_phone").label("invoice_phone"),literal_column("hospitals.invoice_email").label("invoice_email"),literal_column("hospitals.invoice_gstin").label("invoice_gstin"),
        ).join(Patient, Patient.hospital_id == Hospital.id).where(
            Hospital.id == TENANT, Patient.id == bill.patient_id
        ))).one()
        visit=(await db.execute(select(Encounter.department,User.full_name).outerjoin(User,
            (User.id==Encounter.doctor_id)&(User.hospital_id==Encounter.hospital_id))
            .where(Encounter.hospital_id==TENANT,Encounter.id==bill.encounter_id))).first() if bill.encounter_id else None
        dob=identity.date_of_birth
        issued=bill.created_at.astimezone(timezone(timedelta(hours=5,minutes=30))).date()
        raw_tax = await db.execute(text("""
            SELECT i.tax_percent AS rate,sum(v.base-v.discount) AS taxable,sum(v.tax) AS tax
            FROM public.bill_items i CROSS JOIN LATERAL public.rcm_line_amounts(
              i.quantity,i.unit_price,i.discount_percent,i.tax_percent,i.tax_inclusive
            ) v WHERE i.bill_id=:bid AND i.hospital_id=public.hms_current_hospital_id()
              AND NOT i.is_deleted AND NOT i.is_package_included
            GROUP BY i.tax_percent ORDER BY i.tax_percent
        """), {"bid": bill.id})
        return {
            "hospital":identity.name,
            "address":identity.invoice_address,"phone":identity.invoice_phone,
            "email":identity.invoice_email,"gstin":identity.invoice_gstin,
            "age":issued.year-dob.year-((issued.month,issued.day)<(dob.month,dob.day)) if dob else None,
            "gender":identity.gender.value if identity.gender else None,
            "doctor":visit.full_name if visit else None,"department":visit.department if visit else None,
            "abha": mask_identifier(identity.abha_id)
            if identity.abha_id and get_settings().ABDM_ENABLED else None,
            "tax_breakdown": [dict(row) for row in raw_tax.mappings()],
        }


billing_service = BillingService()
