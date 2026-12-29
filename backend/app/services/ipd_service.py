"""Inpatient workflows sharing the hospital's encounters and billing ledger."""

import json
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.encryption import decrypt_field, encrypt_field, hash_field
from app.core.wasa_security import mask_identifier
from app.models.billing import PaymentMethod
from app.models.ipd import DEFAULT_TEMPLATES, Payer
from app.schemas import ipd
from app.schemas.billing import PaymentCreate
from app.services.billing_service import billing_audit, billing_service

CENT = Decimal("0.01")
DEFAULT_SECTIONS = ["Diagnoses", "Hospital course", "Investigations", "Medication and follow-up"]


async def rows(db: AsyncSession, sql: str, **values: Any) -> list[dict]:
    result = await db.execute(text(sql), values)
    return [dict(row) for row in result.mappings()]


async def one(db: AsyncSession, sql: str, missing: str, **values: Any) -> dict:
    result = (await db.execute(text(sql), values)).mappings().one_or_none()
    if result is None:
        raise HTTPException(404, missing)
    return dict(result)


async def run(db: AsyncSession, sql: str, **values: Any) -> None:
    await db.execute(text(sql), values)


async def audit(db: AsyncSession, user: dict, entity: str, record: Any, action=AuditAction.UPDATE):
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=action, entity_type=entity, entity_id=str(record)
    )


async def bed_map(db: AsyncSession, hid: str) -> list[dict]:
    return await rows(
        db,
        """
        SELECT b.id,b.bed_number,b.bed_type,b.daily_charge,w.id AS ward_id,w.name AS ward,
          w.ward_type,w.floor,a.id AS admission_id,a.admission_date,t.nursing_daily,
          s.started_at,s.bed_daily AS stay_bed,s.nursing_daily AS stay_nursing,
          CASE WHEN a.id IS NOT NULL THEN 'OCCUPIED'
            ELSE COALESCE(h.state,b.status::text) END AS status
        FROM public.beds b JOIN public.wards w ON (w.hospital_id,w.id)=(b.hospital_id,b.ward_id)
        LEFT JOIN public.admissions a ON a.hospital_id=b.hospital_id AND a.bed_id=b.id
           AND a.status='ADMITTED' AND NOT a.is_deleted
        LEFT JOIN public.ipd_bed_tariffs t ON (t.hospital_id,t.bed_id)=(b.hospital_id,b.id)
        LEFT JOIN public.ipd_bed_stays s ON (s.hospital_id,s.admission_id,s.bed_id)=(a.hospital_id,a.id,b.id)
          AND s.ended_at IS NULL
        LEFT JOIN public.ipd_housekeeping_tasks h ON h.bed_id=b.id AND h.state<>'COMPLETE'
        WHERE b.hospital_id=:hid AND w.is_active AND NOT w.is_deleted AND NOT b.is_deleted
        ORDER BY w.floor,w.name,b.bed_number,b.id
    """,
        hid=hid,
    )


async def lock_case(db: AsyncSession, hid: str, aid: Any, open_billing: bool = False) -> dict:
    case = await one(
        db,
        """
        SELECT a.id,a.patient_id,a.encounter_id,a.bed_id,a.admission_date,a.status,c.bill_id,c.billing_stopped_at
        FROM public.admissions a JOIN public.ipd_cases c ON (c.hospital_id,c.admission_id)=(a.hospital_id,a.id)
        WHERE a.hospital_id=:hid AND a.id=:aid AND NOT a.is_deleted FOR UPDATE OF a
    """,
        "Inpatient case not found",
        hid=hid,
        aid=aid,
    )
    if case["status"] != "ADMITTED" or (open_billing and case["billing_stopped_at"] is not None):
        raise HTTPException(409, "The inpatient case is closed for this operation")
    return case


async def lock_bed(db: AsyncSession, hid: str, bid: Any) -> dict:
    return await one(
        db,
        """
        SELECT b.id,b.status,b.daily_charge,w.ward_type,COALESCE(t.nursing_daily,0) AS nursing_daily
        FROM public.beds b JOIN public.wards w ON (w.hospital_id,w.id)=(b.hospital_id,b.ward_id)
        LEFT JOIN public.ipd_bed_tariffs t ON t.bed_id=b.id AND t.hospital_id=b.hospital_id
        WHERE b.id=:bid AND b.hospital_id=:hid AND NOT b.is_deleted AND NOT w.is_deleted AND w.is_active
        FOR UPDATE OF b
    """,
        "Bed not found",
        hid=hid,
        bid=bid,
    )


async def set_bed(db: AsyncSession, bid: Any, status: str) -> None:
    await run(
        db,
        "UPDATE public.beds SET status=CAST(:status AS bed_status_enum),updated_at=now() WHERE id=:bid",
        bid=bid,
        status=status,
    )


async def start_stay(db: AsyncSession, aid: Any, bed: dict, at: datetime):
    await run(
        db,
        """
        INSERT INTO public.ipd_bed_stays(admission_id,bed_id,started_at,bed_daily,nursing_daily)
        VALUES (:aid,:bid,:at,:bed_daily,:nursing)
    """,
        aid=aid,
        bid=bed["id"],
        at=at,
        bed_daily=bed["daily_charge"],
        nursing=bed["nursing_daily"],
    )


def prorate(rate: Decimal, start: datetime, end: datetime) -> Decimal:
    delta = end - start
    seconds = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000
    return (rate * max(seconds, Decimal(0)) / 86400).quantize(CENT, rounding=ROUND_HALF_UP)


async def post_charge(
    db: AsyncSession,
    aid: Any,
    source: str,
    reference: Any,
    code: str,
    kind: str,
    description: str,
    price: Decimal | None,
    quantity: int = 1,
):
    await run(
        db,
        """
        SELECT public.ipd_post_charge(:aid,:source,:reference,:code,CAST(:kind AS bill_item_type_enum),
                                       :description,:price,:quantity)
    """,
        aid=aid,
        source=source,
        reference=reference,
        code=code,
        kind=kind,
        description=description,
        price=price,
        quantity=quantity,
    )


async def close_stay(db: AsyncSession, aid: Any, at: datetime):
    stay = await one(
        db,
        """
        UPDATE public.ipd_bed_stays SET ended_at=:at WHERE admission_id=:aid AND ended_at IS NULL
        RETURNING id,started_at,bed_daily,nursing_daily
    """,
        "Open bed stay not found",
        aid=aid,
        at=at,
    )
    for code, column, label in (
        ("BED_CHARGE", "bed_daily", "Pro-rated bed stay"),
        ("NURSING", "nursing_daily", "Pro-rated nursing"),
    ):
        amount = prorate(stay[column], stay["started_at"], at)
        await post_charge(db, aid, code, stay["id"], code, code, label, amount)


async def admit(db: AsyncSession, user: dict, data: ipd.Admit) -> dict:
    hid = user["hospital_id"]
    encounter = await one(
        db,
        """
        SELECT id,patient_id,status,encounter_type FROM public.encounters WHERE id=:id AND hospital_id=:hid
        AND NOT is_deleted FOR UPDATE
    """,
        "Encounter not found",
        id=data.encounter_id,
        hid=hid,
    )
    if encounter["status"] not in {"CHECKED_IN", "IN_PROGRESS"} or encounter[
        "encounter_type"
    ] not in {"OPD", "EMERGENCY"}:
        raise HTTPException(409, "Select an active OPD or emergency encounter")
    bed = await lock_bed(db, hid, data.bed_id)
    if bed["status"] != "AVAILABLE":
        raise HTTPException(409, "This bed is no longer available")
    package = None
    if data.package_id:
        package = await one(
            db,
            "SELECT id,name,price FROM public.care_packages WHERE id=:id AND hospital_id=:hid",
            "Care package not found",
            id=data.package_id,
            hid=hid,
        )
    at, aid, bill_id = datetime.now(UTC), uuid4(), uuid4()
    try:
        await run(
            db,
            """
            INSERT INTO public.admissions(id,encounter_id,patient_id,bed_id,admitted_by,admission_date,expected_discharge)
            VALUES (:aid,:eid,:pid,:bid,:uid,:at,:expected)
        """,
            aid=aid,
            eid=encounter["id"],
            pid=encounter["patient_id"],
            bid=bed["id"],
            uid=user["user_id"],
            at=at,
            expected=data.expected_discharge,
        )
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise HTTPException(
                409, "Patient, encounter or bed already has an active admission"
            ) from exc
        raise
    open_bill = await db.scalar(text("""
        SELECT b.id FROM public.bills b
        WHERE b.hospital_id=:hid AND b.encounter_id=:eid AND b.patient_id=:pid AND NOT b.is_deleted
          AND b.rcm_legacy_total IS NULL AND b.bill_type<>'IPD'
          AND b.payment_status='PENDING'
          AND NOT EXISTS(SELECT FROM public.payments p WHERE p.hospital_id=b.hospital_id AND p.bill_id=b.id)
          AND NOT EXISTS(SELECT FROM public.bill_payer_splits p WHERE p.hospital_id=b.hospital_id AND p.bill_id=b.id)
        ORDER BY b.created_at,b.id LIMIT 1 FOR UPDATE OF b
    """), {"hid": hid, "eid": encounter["id"], "pid": encounter["patient_id"]})
    if open_bill:
        bill_id = open_bill
        await run(db, "UPDATE public.bills SET bill_type='IPD' WHERE id=:bid", bid=bill_id)
    else:
        await run(
            db,
            """
            INSERT INTO public.bills(id,bill_number,encounter_id,patient_id,bill_type,created_by)
            VALUES (:bill,public.hms_billing_number('INV'),:eid,:pid,'IPD',:uid)
            """,
            bill=bill_id,
            eid=encounter["id"],
            pid=encounter["patient_id"],
            uid=user["user_id"],
        )
    await run(
        db,
        "INSERT INTO public.ipd_cases(admission_id,bill_id) VALUES (:aid,:bill)",
        aid=aid,
        bill=bill_id,
    )
    await run(
        db,
        "INSERT INTO public.bill_payer_splits(bill_id,payer,share_bps) VALUES (:bill,'SELF_PAY',10000)",
        bill=bill_id,
    )
    await start_stay(db, aid, bed, at)
    if package:
        await run(
            db,
            "INSERT INTO public.ipd_case_packages(admission_id,package_id) VALUES (:aid,:pid)",
            aid=aid,
            pid=package["id"],
        )
        await post_charge(
            db,
            aid,
            "PACKAGE",
            package["id"],
            "PACKAGE",
            "PROCEDURE",
            "Care package",
            package["price"],
        )
    await set_bed(db, bed["id"], "OCCUPIED")
    await run(
        db,
        "UPDATE public.encounters SET status='ADMITTED',updated_at=now() WHERE id=:id",
        id=encounter["id"],
    )
    await audit(db, user, "IPDAdmission", aid, AuditAction.CREATE)
    return {"admission_id": aid, "bill_id": bill_id}


async def request_cleaning(db: AsyncSession, aid: Any, bid: Any):
    await run(
        db,
        "INSERT INTO public.ipd_housekeeping_tasks(admission_id,bed_id) VALUES (:aid,:bid)",
        aid=aid,
        bid=bid,
    )
    await set_bed(db, bid, "RESERVED")


async def transfer(db: AsyncSession, user: dict, aid: Any, data: ipd.Transfer) -> dict:
    hid = user["hospital_id"]
    case = await lock_case(db, hid, aid, open_billing=True)
    if str(data.bed_id) == str(case["bed_id"]):
        raise HTTPException(409, "Select a different bed")
    beds = {}
    for bid in sorted((str(data.bed_id), str(case["bed_id"]))):
        beds[bid] = await lock_bed(db, hid, bid)
    target = beds[str(data.bed_id)]
    if target["status"] != "AVAILABLE":
        raise HTTPException(409, "The destination bed is no longer available")
    at = datetime.now(UTC)
    await close_stay(db, aid, at)
    await start_stay(db, aid, target, at)
    await request_cleaning(db, aid, case["bed_id"])
    await set_bed(db, target["id"], "OCCUPIED")
    await run(
        db,
        "UPDATE public.admissions SET bed_id=:bid,updated_at=now() WHERE id=:aid",
        bid=target["id"],
        aid=aid,
    )
    result = await one(
        db,
        """
        INSERT INTO public.bed_transfer_logs(admission_id,from_bed_id,to_bed_id,transferred_at,reason,transferred_by)
        VALUES (:aid,:old,:new,:at,:reason,:uid) RETURNING id
    """,
        "Transfer failed",
        aid=aid,
        old=case["bed_id"],
        new=target["id"],
        at=at,
        reason=encrypt_field(data.reason),
        uid=user["user_id"],
    )
    await audit(db, user, "IPDBedTransfer", result["id"], AuditAction.CREATE)
    return result


async def bed_status(db: AsyncSession, user: dict, bid: Any, status: str):
    bed = await lock_bed(db, user["hospital_id"], bid)
    if bed["status"] == "OCCUPIED" or await db.scalar(
        text("""
        SELECT EXISTS (SELECT FROM public.admissions WHERE bed_id=:bid AND status='ADMITTED' AND NOT is_deleted)
    """),
        {"bid": bid},
    ):
        raise HTTPException(409, "An occupied bed can only be released by transfer or discharge")
    task = (
        (
            await db.execute(
                text("""
        SELECT id,state FROM public.ipd_housekeeping_tasks WHERE bed_id=:bid AND state<>'COMPLETE'
    """),
                {"bid": bid},
            )
        )
        .mappings()
        .one_or_none()
    )
    if task:
        expected = {"HOUSEKEEPING": "CLEANING", "CLEANING": "COMPLETE"}[task["state"]]
        if status != expected:
            raise HTTPException(409, "Complete the housekeeping steps in order")
        await run(
            db,
            "UPDATE public.ipd_housekeeping_tasks SET state=:status,updated_at=now() WHERE id=:id",
            status=status,
            id=task["id"],
        )
        if status == "COMPLETE":
            await set_bed(db, bid, "AVAILABLE")
    else:
        if status in {"CLEANING", "COMPLETE"}:
            raise HTTPException(409, "No housekeeping task is open for this bed")
        await set_bed(db, bid, status)
    await audit(db, user, "IPDBed", bid)
    return {"id": bid}


async def ledger(db: AsyncSession, hid: str, aid: Any) -> dict:
    # Serialize the snapshot with transfers and billing closure (same lock order).
    await one(db, """
        SELECT id FROM public.admissions WHERE hospital_id=:hid AND id=:aid FOR SHARE
    """, "Inpatient ledger not found", hid=hid, aid=aid)
    header = await one(
        db,
        """
        SELECT statement_timestamp() AS estimated_at,a.admission_date,
          (SELECT max(transferred_at) FROM public.bed_transfer_logs
           WHERE hospital_id=:hid AND admission_id=:aid) AS last_transfer_at,
          b.id,b.bill_number,b.subtotal,b.discount_amount,b.tax_amount,b.total_amount,b.payment_status,
          c.billing_stopped_at,a.actual_discharge
        FROM public.ipd_cases c JOIN public.bills b ON (b.hospital_id,b.id)=(c.hospital_id,c.bill_id)
        JOIN public.admissions a ON (a.hospital_id,a.id)=(c.hospital_id,c.admission_id)
        WHERE c.hospital_id=:hid AND c.admission_id=:aid AND b.patient_id=a.patient_id
          AND NOT b.is_deleted AND NOT a.is_deleted FOR SHARE OF b
    """,
        "Inpatient ledger not found",
        hid=hid,
        aid=aid,
    )
    bid = header["id"]
    header["shares_locked"] = bool(await db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.payments WHERE hospital_id=:hid AND bill_id=:bid AND NOT is_deleted)
    """), {"hid": hid, "bid": bid}))
    header["items"] = await rows(
        db,
        """
        SELECT id,description,quantity,unit_price,total,ipd_charge_code,is_package_included,ipd_unpriced,created_at
        FROM public.bill_items WHERE hospital_id=:hid AND bill_id=:bid AND NOT is_deleted ORDER BY created_at,id
    """,
        hid=hid,
        bid=bid,
    )
    from app.services.finance import document_label
    header["bill_number"]=document_label(header["bill_number"])
    intervals = await rows(db, """
        SELECT s.id,w.name AS ward,b.bed_number,s.started_at,s.ended_at,s.bed_daily,s.nursing_daily
        FROM public.ipd_bed_stays s
        JOIN public.beds b ON (b.hospital_id,b.id)=(s.hospital_id,s.bed_id)
        JOIN public.wards w ON (w.hospital_id,w.id)=(b.hospital_id,b.ward_id)
        WHERE s.hospital_id=:hid AND s.admission_id=:aid ORDER BY s.started_at,s.id
    """, hid=hid, aid=aid)
    posted = await rows(db, """
        SELECT i.reference_id,i.ipd_source AS code,a.base-a.discount AS base,
          i.is_package_included AS included,CASE WHEN i.is_package_included THEN 0 ELSE a.tax END AS gst,
          i.total
        FROM public.bill_items i CROSS JOIN LATERAL public.rcm_line_amounts(
          i.quantity,i.unit_price,i.discount_percent,i.tax_percent,i.tax_inclusive) a
        WHERE i.hospital_id=:hid AND i.bill_id=:bid AND NOT i.is_deleted
          AND i.ipd_source IN ('BED_CHARGE','NURSING') ORDER BY i.ipd_source
    """, hid=hid, bid=bid)
    current = await billing_service.open_stay_lines(db, bid, header["estimated_at"])
    by_stay: dict[str, list[dict]] = {}
    for line in posted:
        by_stay.setdefault(str(line.pop("reference_id")), []).append(line)
    for stay in intervals:
        key = str(stay.pop("id"))
        stay["lines"] = by_stay.get(key, []) if stay["ended_at"] else current
    header["stays"] = intervals
    header["advances"] = await rows(db, """
        SELECT a.receipt_number,a.received_at,a.amount,a.method,a.depositor,
          a.amount-coalesce((SELECT sum(m.amount) FROM public.ipd_advance_movements m
           WHERE (m.hospital_id,m.advance_id)=(a.hospital_id,a.request_id)),0) AS available
        FROM public.ipd_advances a WHERE a.hospital_id=:hid AND a.admission_id=:aid
        ORDER BY received_at DESC,receipt_number DESC
    """, hid=hid, aid=aid)
    header["movements"] = await rows(db, """
        SELECT a.receipt_number,m.kind,m.amount,m.recorded_at,m.document_number,a.method
        FROM public.ipd_advances a JOIN public.ipd_advance_movements m
          ON (m.hospital_id,m.advance_id)=(a.hospital_id,a.request_id)
        WHERE a.hospital_id=:hid AND a.admission_id=:aid ORDER BY m.recorded_at DESC
    """, hid=hid, aid=aid)
    header["advance_balance"] = sum((a["available"] for a in header["advances"]), Decimal(0))
    header["estimated_unposted_stay"] = sum((line["total"] for line in current), Decimal(0))
    header["payers"] = await payer_balances(db, header["id"], header["total_amount"])
    header["payments"] = await rows(db, """
        SELECT payment_date AS at_time,receipt_number AS document_number,payment_method::text AS method,
               amount,coalesce(ipd_payer,'SELF_PAY') AS payer,0 AS credit,'PAYMENT' AS kind
          FROM public.payments WHERE hospital_id=:hid AND bill_id=:bid AND NOT is_deleted
        UNION ALL
        SELECT r.refunded_at,r.credit_note_number,r.refund_method::text,r.amount,
               coalesce(p.ipd_payer,'SELF_PAY'),r.credit_amount,'REFUND'
          FROM public.bill_refunds r JOIN public.payments p
            ON (p.hospital_id,p.bill_id,p.id)=(r.hospital_id,r.bill_id,r.payment_id)
          WHERE r.hospital_id=:hid AND r.bill_id=:bid
        ORDER BY at_time,document_number
    """, hid=hid, bid=bid)
    header["settlement"] = settlement_summary(header)
    return header


def settlement_summary(bill: dict) -> dict:
    zero = Decimal(0)
    held = bill["advance_balance"]
    due = sum((p["balance_due"] for p in bill["payers"]), zero)
    received = sum((p["paid"] for p in bill["payers"]), zero)
    applied = sum((m["amount"] for m in bill["movements"] if m["kind"] == "APPLY"), zero)
    returned = sum((m["amount"] for m in bill["movements"] if m["kind"] == "REFUND"), zero)
    deposits = sum((a["amount"] for a in bill["advances"]), zero)
    direct = sum(((-1 if p["kind"] == "REFUND" else 1) * p["amount"]
                  for p in bill["payments"] if p["method"] != "ADVANCE"), zero)
    checks = []
    if bill["payment_status"] == "CANCELLED" or not bill["payers"] or (
        received + due != bill["total_amount"] or direct + applied != received
        or deposits != held + applied + returned or any(a["available"] < 0 for a in bill["advances"])
    ):
        checks.append("Review invoice and ledger differences")
    if any(i["ipd_unpriced"] for i in bill["items"]):
        checks.append("Price all charges")
    if not bill["billing_stopped_at"]:
        checks.append("Post final stay charges when treatment ends")
    if due:
        checks.append("Apply available self-pay credit or collect payer balances")
    if held:
        checks.append("Reconcile remaining advances")
    return {"ready": not checks, "steps": checks, "due": due, "direct": direct,
            "applied": applied, "returned": returned, "deposits": deposits, "received": received}


async def payer_balances(db: AsyncSession, bid: Any, total: Decimal) -> list[dict]:
    return await billing_service.payer_balances(db, bid, total)


async def refresh_bill(db: AsyncSession, aid: Any):
    await run(db, "SELECT public.ipd_refresh_bill(:aid)", aid=aid)


async def collect_advance(db: AsyncSession, user: dict, aid: Any, data: ipd.Advance) -> dict:
    hid = user["hospital_id"]
    case = await lock_case(db, hid, aid, open_billing=True)
    # Serialize the hospital's independent ADV series, including retries across admissions.
    await run(db, "SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))", key=f"advance:{hid}")
    digest = hash_field(data.reference) if data.reference else None
    details = {"name": data.depositor_name, "relation": data.relationship,
               "phone": mask_identifier(data.mobile) if data.mobile else None}
    existing = await rows(db, """
        SELECT receipt_cipher,admission_id,amount,method,depositor,reference_hash,received_by,receipt_number
        FROM public.ipd_advances WHERE hospital_id=:hid AND request_id=:rid
    """, hid=hid, rid=data.request_id)
    if existing:
        row = existing[0]
        saved = json.loads(decrypt_field(row["receipt_cipher"])) if row["receipt_cipher"] else {}
        if (saved.get("depositor") != details or str(row["admission_id"]) != str(aid) or str(row["received_by"]) != str(user["user_id"])
                or row["amount"] != data.amount or row["method"] != data.method
                or row["depositor"] != data.depositor or row["reference_hash"] != digest):
            raise HTTPException(409, "Advance request already used. Review the receipt history.")
        return {"receipt_number": row["receipt_number"]}
    prefix = await db.scalar(text("""
        SELECT 'ADV-' || to_char(statement_timestamp() AT TIME ZONE 'Asia/Kolkata','YYYYMMDD') || '-'
    """))
    seq = await db.scalar(text("""
        SELECT count(*)+1 FROM public.ipd_advances WHERE hospital_id=:hid AND receipt_number LIKE :pattern
    """), {"hid": hid, "pattern": prefix + "%"})
    number = f"{prefix}{seq:04d}"
    meta = await one(db, """
        SELECT h.name AS hospital,concat_ws(' | ',h.invoice_address,h.invoice_phone,h.invoice_email) AS contact,
               w.name AS ward,b.bed_number,u.full_name AS cashier
        FROM public.hospitals h JOIN public.users u ON u.hospital_id=h.id
        JOIN public.beds b ON b.hospital_id=h.id JOIN public.wards w ON w.id=b.ward_id AND w.hospital_id=h.id
        WHERE h.id=:hid AND b.id=:bed AND u.id=:uid
    """, "Admission details unavailable", hid=hid, bed=case["bed_id"], uid=user["user_id"])
    patient = await admission_identity(db, hid, aid)
    meta.update(depositor=details, patient=patient["full_name"], uhid=patient["registration_number"])
    inserted = await db.scalar(text("""
        INSERT INTO public.ipd_advances(hospital_id,admission_id,request_id,received_by,
          receipt_number,amount,method,depositor,reference_cipher,reference_hash,receipt_cipher)
        VALUES(:hid,:aid,:rid,:uid,:num,:amount,:method,:who,:cipher,:digest,:snapshot)
        ON CONFLICT DO NOTHING RETURNING receipt_number
    """), {"hid": hid, "aid": aid, "rid": data.request_id, "uid": user["user_id"],
           "snapshot": encrypt_field(json.dumps(meta)), "num": number, "amount": data.amount, "method": data.method, "who": data.depositor,
           "cipher": encrypt_field(data.reference) if data.reference else None, "digest": digest})
    if not inserted:
        raise HTTPException(409, "Duplicate advance reference. Review the receipt history.")
    await audit(db, user, "IPDAdvance", data.request_id, AuditAction.CREATE)
    return {"receipt_number": number}


async def move_advance(db: AsyncSession, user: dict, aid: Any, number: str, data: ipd.AdvanceMovement):
    hid = user["hospital_id"]
    case = await lock_case(db, hid, aid)
    evidence = data.reason
    if data.kind == "REFUND":
        if user["role"] not in {"SUPER_ADMIN", "HOSPITAL_ADMIN"}:
            raise HTTPException(403, "Administrator required")
        if not data.reason or not data.funds_returned:
            raise HTTPException(422, "Provide a reason and confirm funds were returned")
        evidence = json.dumps({"reason": data.reason, "returned": True, "override": data.override,
                               "justification": data.justification})
    receipt = await one(db, """
        SELECT request_id,amount FROM public.ipd_advances
        WHERE hospital_id=:hid AND admission_id=:aid AND receipt_number=:num
    """, "Advance not found", hid=hid, aid=aid, num=number)
    prior = await rows(db, """
        SELECT * FROM public.ipd_advance_movements WHERE hospital_id=:hid AND request_id=:rid
    """, hid=hid, rid=data.request_id)
    if prior:
        row = prior[0]
        reason = decrypt_field(row["reason_cipher"]) if row["reason_cipher"] else None
        if (row["advance_id"] != receipt["request_id"] or row["amount"] != data.amount
                or row["kind"] != data.kind or str(row["actor_id"]) != str(user["user_id"])
                or reason != evidence):
            raise HTTPException(409, "Request already used with different details")
        return {"document_number": row["document_number"]}
    used = await db.scalar(text("""
        SELECT coalesce(sum(amount),0) FROM public.ipd_advance_movements
        WHERE hospital_id=:hid AND advance_id=:adv
    """), {"hid": hid, "adv": receipt["request_id"]})
    if data.amount > receipt["amount"] - used:
        raise HTTPException(409, "Amount exceeds remaining advance")
    if data.kind == "APPLY":
        payment = await billing_service.record_payment(db, PaymentCreate(
            bill_id=case["bill_id"], amount=data.amount, payment_method=PaymentMethod.ADVANCE, transaction_reference=None,
            payer=Payer.SELF_PAY, notes=f"Applied from {number}"
        ), user["user_id"], from_advance=True)
        document = payment.receipt_number
    else:
        await run(db, "SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))", key=f"advance:{hid}")
        await run(db, "SELECT id FROM public.bills WHERE id=:bid AND hospital_id=:hid FOR UPDATE",
                  bid=case["bill_id"], hid=hid)
        view = await ledger(db, hid, aid)
        due = sum(p["balance_due"] for p in view["payers"])
        excess = view["advance_balance"] - due - view["estimated_unposted_stay"]
        if view["billing_stopped_at"]:
            if data.amount > excess:
                raise HTTPException(409, "Reserve posted dues. Refresh and apply credit before refunding.")
        elif (data.amount > excess or data.amount == receipt["amount"]-used
              or any(i["ipd_unpriced"] for i in view["items"])) and (
                  not data.override or not data.justification):
            raise HTTPException(409, "Refresh balances. This refund requires explicit override and justification.")
        seq = await db.scalar(text("""
            SELECT count(*)+1 FROM public.ipd_advance_movements WHERE hospital_id=:hid AND kind='REFUND'
        """), {"hid": hid})
        document = f"ARF-{seq:08d}"
    saved = await db.scalar(text("""
        INSERT INTO public.ipd_advance_movements(hospital_id,request_id,advance_id,actor_id,kind,
            amount,document_number,reason_cipher)
        VALUES(:hid,:rid,:adv,:actor,:kind,:amount,:num,:reason)
        ON CONFLICT DO NOTHING RETURNING document_number
    """), {"hid": hid, "rid": data.request_id, "adv": receipt["request_id"], "actor": user["user_id"],
           "kind": data.kind, "amount": data.amount, "num": document,
           "reason": encrypt_field(evidence) if evidence else None})
    if not saved:
        raise HTTPException(409, "Advance movement already recorded")
    await audit(db, user, "IPDAdvanceMovement", data.request_id, AuditAction.CREATE)
    return {"document_number": document}


async def has_credit(db: AsyncSession, hid: str, aid: Any) -> bool:
    return bool(await db.scalar(text("""
        SELECT EXISTS(SELECT FROM public.ipd_advances a WHERE hospital_id=:hid AND admission_id=:aid
          AND amount > coalesce((SELECT sum(m.amount) FROM public.ipd_advance_movements m
          WHERE (m.hospital_id,m.advance_id)=(a.hospital_id,a.request_id)),0))
    """), {"hid": hid, "aid": aid}))


async def record_payment(db: AsyncSession, user: dict, aid: Any, data: ipd.PayerPayment) -> dict:
    case = await lock_case(db, user["hospital_id"], aid)
    payment = await billing_service.record_payment(
        db, PaymentCreate(bill_id=case["bill_id"], **data.model_dump()), user["user_id"]
    )
    return {"id": payment.id}


async def set_splits(db: AsyncSession, user: dict, aid: Any, data: ipd.SplitUpdate):
    case = await lock_case(db, user["hospital_id"], aid)
    bid = case["bill_id"]
    if await db.scalar(
        text("SELECT EXISTS(SELECT FROM public.payments WHERE bill_id=:bid AND NOT is_deleted)"),
        {"bid": bid},
    ):
        raise HTTPException(409, "Payer shares are fixed once payments are posted")
    for payer in Payer:
        await run(
            db,
            """
            INSERT INTO public.bill_payer_splits(bill_id,payer,share_bps) VALUES (:bid,:payer,:share)
            ON CONFLICT (bill_id,payer) DO UPDATE SET share_bps=excluded.share_bps
        """,
            bid=bid,
            payer=payer,
            share=data.shares.get(payer, 0),
        )
    await refresh_bill(db, aid)
    await audit(db, user, "IPDPayerSplit", bid)
    return {"id": bid}


async def save_preauth(db: AsyncSession, user: dict, aid: Any, data: ipd.Preauth):
    await lock_case(db, user["hospital_id"], aid)
    values = data.model_dump()
    for field in ("policy_number", "preauth_reference_id"):
        if values[field]:
            values[field] = encrypt_field(values[field])
    result = await one(
        db,
        """
        INSERT INTO public.ipd_insurance_preauths(admission_id,insurer_name,tpa_name,policy_number,
             approved_amount,status,preauth_reference_id)
        VALUES (:aid,:insurer_name,:tpa_name,:policy_number,:approved_amount,:status,:preauth_reference_id)
        ON CONFLICT (admission_id) DO UPDATE SET
          insurer_name=excluded.insurer_name,tpa_name=excluded.tpa_name,policy_number=excluded.policy_number,
          approved_amount=excluded.approved_amount,status=excluded.status,preauth_reference_id=excluded.preauth_reference_id
        RETURNING id
    """,
        "Pre-authorization not saved",
        aid=aid,
        **values,
    )
    await refresh_bill(db, aid)
    await audit(db, user, "IPDPreauthorization", result["id"])
    return result


async def preauth_detail(db: AsyncSession, hid: str, aid: Any):
    records = await rows(
        db,
        """
        SELECT id,admission_id,insurer_name,tpa_name,status,approved_amount,utilized_amount,
               policy_number,preauth_reference_id,updated_at
        FROM public.ipd_insurance_preauths WHERE hospital_id=:hid AND admission_id=:aid
    """,
        hid=hid,
        aid=aid,
    )
    if not records:
        return None
    record = records[0]
    record["policy_number_masked"] = mask_identifier(decrypt_field(record.pop("policy_number")))
    reference = record.pop("preauth_reference_id")
    record["reference_masked"] = mask_identifier(decrypt_field(reference)) if reference else None
    return record


async def add_supply(db: AsyncSession, user: dict, aid: Any, data: ipd.Supply):
    await lock_case(db, user["hospital_id"], aid)
    code = "SUPPLY:" + data.code
    if len(code) > 100:
        raise HTTPException(422, "Supply code is too long")
    await post_charge(
        db, aid, "SUPPLY", data.event_id, code, "OTHER", "Inpatient supply", None, data.quantity
    )
    await audit(db, user, "IPDSupply", data.event_id, AuditAction.CREATE)
    return {"id": data.event_id}


async def configure_package(db: AsyncSession, user: dict, data: ipd.PackageCreate):
    result = await one(
        db,
        """
        INSERT INTO public.care_packages (name,price) VALUES (:name,:price)
        ON CONFLICT (hospital_id,name) DO NOTHING RETURNING id
    """,
        "Package name is already in use",
        name=data.name,
        price=data.price,
    )
    for code in sorted(set(data.inclusion_codes) - {"PACKAGE"}):
        await run(
            db,
            "INSERT INTO public.package_inclusions(package_id,charge_code) VALUES (:id,:code)",
            id=result["id"],
            code=code,
        )
    await audit(db, user, "IPDCarePackage", result["id"], AuditAction.CREATE)
    return result


async def set_tariff(db: AsyncSession, user: dict, data: ipd.ChargeTariff):
    await run(
        db,
        """
        INSERT INTO public.ipd_charge_tariffs(charge_code,price) VALUES (:code,:price)
        ON CONFLICT (hospital_id,charge_code) DO UPDATE SET price=excluded.price
    """,
        code=data.code,
        price=data.price,
    )
    await audit(db, user, "IPDChargeTariff", user["hospital_id"])
    return {"code": data.code}


async def set_bed_tariff(db: AsyncSession, user: dict, bid: Any, data: ipd.BedTariff):
    await lock_bed(db, user["hospital_id"], bid)
    await run(
        db,
        "UPDATE public.beds SET daily_charge=:price,updated_at=now() WHERE id=:id",
        price=data.bed_daily,
        id=bid,
    )
    await run(
        db,
        """
        INSERT INTO public.ipd_bed_tariffs(bed_id,nursing_daily) VALUES (:id,:price)
        ON CONFLICT (bed_id) DO UPDATE SET nursing_daily=excluded.nursing_daily
    """,
        id=bid,
        price=data.nursing_daily,
    )
    await audit(db, user, "IPDBedTariff", bid)
    return {"id": bid}


async def dose_options(db: AsyncSession, hid: str, aid: Any):
    return await rows(
        db,
        """
        SELECT i.id,i.drug_name,i.dosage,i.route
        FROM public.ipd_cases c JOIN public.admissions a ON a.id=c.admission_id AND a.hospital_id=c.hospital_id
        JOIN public.prescriptions p ON p.encounter_id=a.encounter_id AND p.hospital_id=a.hospital_id
        JOIN public.prescription_items i ON i.prescription_id=p.id AND i.hospital_id=p.hospital_id
        WHERE c.admission_id=:aid AND c.hospital_id=:hid AND p.status::text IN ('SIGNED','DISPENSED')
          AND NOT p.is_deleted AND NOT i.is_deleted ORDER BY i.drug_name,i.id
    """,
        aid=aid,
        hid=hid,
    )


async def schedule_dose(db: AsyncSession, user: dict, aid: Any, data: ipd.DoseSchedule):
    case = await lock_case(db, user["hospital_id"], aid)
    options = await dose_options(db, user["hospital_id"], aid)
    if not any(str(row["id"]) == str(data.prescription_item_id) for row in options):
        raise HTTPException(404, "Signed prescription item for this admission was not found")
    if data.scheduled_time < case["admission_date"] or data.scheduled_time > datetime.now(
        UTC
    ) + timedelta(days=90):
        raise HTTPException(422, "Dose time must be within the inpatient scheduling window")
    result = await one(
        db,
        """
        INSERT INTO public.emar_schedules(admission_id,prescription_item_id,administration_type,scheduled_time,iv_rate_ml_hr)
        VALUES (:aid,:prescription_item_id,:administration_type,:scheduled_time,:iv_rate_ml_hr)
        ON CONFLICT (admission_id,prescription_item_id,scheduled_time) DO NOTHING RETURNING id
    """,
        "Dose is already scheduled",
        aid=aid,
        **data.model_dump(),
    )
    await audit(db, user, "IPDDoseSchedule", result["id"], AuditAction.CREATE)
    return result


async def doses(db: AsyncSession, hid: str, aid: Any):
    result = await rows(
        db,
        """
        SELECT s.id,s.scheduled_time,s.administration_type,s.iv_rate_ml_hr,i.drug_name,i.dosage,i.route,
            COALESCE(a.status,'DUE') AS status,a.administered_at,a.recorded_at,a.remarks
        FROM public.emar_schedules s JOIN public.prescription_items i ON i.id=s.prescription_item_id
        LEFT JOIN public.emar_administrations a ON a.schedule_id=s.id
        WHERE s.hospital_id=:hid AND s.admission_id=:aid ORDER BY s.scheduled_time,s.id LIMIT 250
    """,
        hid=hid,
        aid=aid,
    )
    for entry in result:
        if entry["remarks"]:
            entry["remarks"] = decrypt_field(entry["remarks"])
    return result


async def administer(db: AsyncSession, user: dict, sid: Any, data: ipd.DoseRecord):
    hid = user["hospital_id"]
    schedule = await one(
        db,
        "SELECT * FROM public.emar_schedules WHERE id=:sid AND hospital_id=:hid",
        "Dose schedule not found",
        sid=sid,
        hid=hid,
    )
    case = await lock_case(db, hid, schedule["admission_id"])
    given = data.status == "GIVEN"
    if given:
        allowed = await rows(
            db,
            """
            SELECT d.id FROM public.dispensings d
            JOIN public.prescription_items i ON i.id=d.prescription_item_id AND i.hospital_id=d.hospital_id
            JOIN public.prescriptions p ON p.id=i.prescription_id AND p.hospital_id=i.hospital_id
            WHERE d.hospital_id=:hid AND d.prescription_item_id=:item AND d.patient_id=:pid AND p.encounter_id=:eid
              AND p.status::text IN ('SIGNED','DISPENSED') AND NOT d.is_deleted AND NOT p.is_deleted AND NOT i.is_deleted
            LIMIT 1
        """,
            hid=hid,
            item=schedule["prescription_item_id"],
            pid=case["patient_id"],
            eid=case["encounter_id"],
        )
        if not allowed:
            raise HTTPException(409, "No dispensing is recorded for this active prescription item")
    result = await one(
        db,
        """
        INSERT INTO public.emar_administrations(schedule_id,administered_at,administered_by,status,remarks)
        VALUES (:sid,:at,:uid,:status,:remarks) ON CONFLICT (schedule_id) DO NOTHING RETURNING id
    """,
        "Dose outcome is already recorded",
        sid=sid,
        at=datetime.now(UTC) if given else None,
        uid=user["user_id"],
        status=data.status,
        remarks=encrypt_field(data.remarks) if data.remarks else None,
    )
    await audit(db, user, "IPDDoseAdministration", result["id"], AuditAction.CREATE)
    return result


async def schedule_surgery(db: AsyncSession, user: dict, aid: Any, data: ipd.Surgery):
    hid = user["hospital_id"]
    case = await lock_case(db, hid, aid, open_billing=True)
    if data.surgeon_id == data.anesthetist_id:
        raise HTTPException(422, "Select distinct surgeon and anesthetist accounts")
    doctors = await rows(
        db,
        """
        SELECT id FROM public.users WHERE hospital_id=:hid AND id IN (:surgeon,:anesthetist)
            AND role::text='DOCTOR' AND is_active AND NOT is_deleted
    """,
        hid=hid,
        surgeon=data.surgeon_id,
        anesthetist=data.anesthetist_id,
    )
    if len(doctors) != 2:
        raise HTTPException(404, "Both clinicians must be active doctors in this hospital")
    values = data.model_dump()
    values["anesthesia_notes"] = (
        encrypt_field(data.anesthesia_notes) if data.anesthesia_notes else None
    )
    values["procedure_name"] = encrypt_field(data.procedure_name)
    result = await one(
        db,
        """
        INSERT INTO public.ot_schedules(admission_id,patient_id,surgeon_id,anesthetist_id,ot_room,procedure_name,
              scheduled_start,anesthesia_notes,surgeon_fee,ot_charges)
        VALUES (:aid,:patient,:surgeon_id,:anesthetist_id,:ot_room,:procedure_name,:scheduled_start,
              :anesthesia_notes,:surgeon_fee,:ot_charges)
        ON CONFLICT (hospital_id,ot_room,scheduled_start) DO NOTHING RETURNING id
    """,
        "Room is already booked at this time",
        aid=aid,
        patient=case["patient_id"],
        **values,
    )
    await audit(db, user, "IPDSurgery", result["id"], AuditAction.CREATE)
    return result


async def surgery_state(db: AsyncSession, user: dict, sid: Any, status: str):
    current = await one(
        db,
        "SELECT * FROM public.ot_schedules WHERE hospital_id=:hid AND id=:sid",
        "OT schedule not found",
        hid=user["hospital_id"],
        sid=sid,
    )
    await lock_case(db, user["hospital_id"], current["admission_id"], open_billing=True)
    surgery = await one(
        db,
        "SELECT * FROM public.ot_schedules WHERE hospital_id=:hid AND id=:sid FOR UPDATE",
        "OT schedule not found",
        hid=user["hospital_id"],
        sid=sid,
    )
    if user["role"] == "DOCTOR" and user["user_id"] not in {
        str(surgery["surgeon_id"]),
        str(surgery["anesthetist_id"]),
    }:
        raise HTTPException(403, "Only the assigned clinicians may change this surgery")
    transitions = {"SCHEDULED": {"IN_PROGRESS", "CANCELLED"}, "IN_PROGRESS": {"COMPLETED"}}
    if status not in transitions.get(surgery["status"], set()):
        raise HTTPException(409, "This OT status transition is unavailable")
    if status == "IN_PROGRESS":
        await run(
            db,
            "SELECT pg_advisory_xact_lock(hashtextextended(:key,0))",
            key=f"{user['hospital_id']}:ot:{surgery['ot_room']}",
        )
        active = await db.scalar(
            text("""
            SELECT EXISTS(SELECT FROM public.ot_schedules WHERE hospital_id=:hid AND ot_room=:room AND status='IN_PROGRESS')
        """),
            {"hid": user["hospital_id"], "room": surgery["ot_room"]},
        )
        if active:
            raise HTTPException(409, "This operating room is in use")
    await run(
        db,
        """
        UPDATE public.ot_schedules SET status=:status,
            actual_start=CASE WHEN :status='IN_PROGRESS' THEN clock_timestamp() ELSE actual_start END,
            actual_end=CASE WHEN :status='COMPLETED' THEN clock_timestamp() ELSE actual_end END WHERE id=:sid
    """,
        status=status,
        sid=sid,
    )
    if status == "COMPLETED":
        for code, label, column in (
            ("OT_ROOM", "Operating room", "ot_charges"),
            ("SURGEON_FEE", "Surgeon fee", "surgeon_fee"),
        ):
            await post_charge(
                db, surgery["admission_id"], code, sid, code, "PROCEDURE", label, surgery[column]
            )
    await audit(db, user, "IPDSurgery", sid)
    return {"id": sid}


async def surgeries(db: AsyncSession, hid: str, aid: Any):
    result = await rows(
        db,
        """
        SELECT id,ot_room,procedure_name,status,scheduled_start,actual_start,actual_end,anesthesia_notes
        FROM public.ot_schedules WHERE hospital_id=:hid AND admission_id=:aid ORDER BY scheduled_start LIMIT 100
    """,
        hid=hid,
        aid=aid,
    )
    for item in result:
        item["procedure_name"] = decrypt_field(item["procedure_name"])
        if item["anesthesia_notes"]:
            item["anesthesia_notes"] = decrypt_field(item["anesthesia_notes"])
    return result


async def record_telemetry(db: AsyncSession, user: dict, data: ipd.Telemetry):
    case = await lock_case(db, user["hospital_id"], data.admission_id)
    now = datetime.now(UTC)
    if data.recorded_at > now + timedelta(seconds=30) or data.recorded_at < case["admission_date"]:
        raise HTTPException(422, "Reading time is outside this admission")
    bed = await one(
        db,
        """
        SELECT b.id FROM public.ipd_bed_stays s JOIN public.beds b ON b.id=s.bed_id
        JOIN public.wards w ON w.id=b.ward_id
        WHERE s.hospital_id=:hid AND s.admission_id=:aid AND s.bed_id=:bid
          AND w.ward_type::text IN ('ICU','NICU','PICU') AND s.started_at<=:at
          AND (s.ended_at IS NULL OR s.ended_at>:at)
    """,
        "No ICU bed stay matches this reading",
        hid=user["hospital_id"],
        aid=data.admission_id,
        bid=data.bed_id,
        at=data.recorded_at,
    )
    metadata = {"admission_id", "bed_id", "device_id", "recorded_at", "source"}
    values = data.model_dump(include=metadata)
    values["bed_id"] = bed["id"]
    readings = data.model_dump(mode="json", exclude=metadata, exclude_none=True)
    result = await one(
        db,
        """
        INSERT INTO public.icu_telemetry_readings(admission_id,bed_id,device_id,recorded_at,source,encrypted_readings)
        VALUES (:admission_id,:bed_id,:device_id,:recorded_at,:source,:readings)
        ON CONFLICT (admission_id,device_id,recorded_at) DO NOTHING RETURNING id
        """,
        "Monitor sample is already recorded",
        readings=encrypt_field(json.dumps(readings)),
        **values,
    )
    await audit(db, user, "IPDICTelemetry", result["id"], AuditAction.CREATE)
    return result


async def templates(db: AsyncSession, hid: str):
    entries = await rows(
        db,
        "SELECT id,specialty,sections FROM public.discharge_templates WHERE hospital_id=:hid ORDER BY specialty",
        hid=hid,
    )
    stored = {item["specialty"] for item in entries}
    return entries + [
        {"id": None, "specialty": name, "sections": DEFAULT_SECTIONS}
        for name in DEFAULT_TEMPLATES
        if name not in stored
    ]


async def save_template(db: AsyncSession, user: dict, data: ipd.DischargeTemplate):
    sections = list(dict.fromkeys(data.sections))
    return await save_template_row(db, user, data.specialty, json.dumps(sections))


async def save_template_row(db: AsyncSession, user: dict, specialty: str, sections: str):
    result = await one(
        db,
        """
        INSERT INTO public.discharge_templates(specialty,sections) VALUES (:specialty,CAST(:sections AS jsonb))
        ON CONFLICT (hospital_id,specialty) DO UPDATE SET sections=excluded.sections RETURNING id
    """,
        "Template was not saved",
        specialty=specialty,
        sections=sections,
    )
    await audit(db, user, "IPDDischargeTemplate", result["id"])
    return result


async def discharge_draft(db: AsyncSession, hid: str, aid: Any):
    admission = await one(
        db,
        """
        SELECT a.encounter_id,c.billing_stopped_at,a.status,a.actual_discharge
        FROM public.admissions a JOIN public.ipd_cases c ON c.admission_id=a.id AND c.hospital_id=a.hospital_id
        WHERE a.id=:aid AND a.hospital_id=:hid AND NOT a.is_deleted
    """,
        "Admission not found",
        aid=aid,
        hid=hid,
    )
    result = await rows(
        db,
        """
        SELECT id,discharged_at,summary_payload,discharge_type FROM public.ipd_discharges
        WHERE admission_id=:aid AND hospital_id=:hid
    """,
        aid=aid,
        hid=hid,
    )
    if result:
        record = result[0]
        record["summary_payload"] = json.loads(decrypt_field(record["summary_payload"]))
        return record
    eid = admission["encounter_id"]
    return {
        "status": admission["status"],
        "billing_stopped_at": admission["billing_stopped_at"],
        "notes": await rows(
            db,
            """
            SELECT note_type,subjective,objective,assessment,plan,icd_codes,created_at FROM public.clinical_notes
            WHERE hospital_id=:hid AND encounter_id=:eid AND NOT is_deleted ORDER BY created_at DESC,id LIMIT 100
        """,
            hid=hid,
            eid=eid,
        ),
        "labs": await rows(
            db,
            """
            SELECT t.name,r.parameter_name,r.value,r.unit,r.verified_at FROM public.lab_results r
            JOIN public.lab_orders o ON o.id=r.order_id AND o.hospital_id=r.hospital_id
            JOIN public.lab_tests t ON t.id=o.test_id AND t.hospital_id=o.hospital_id
            WHERE o.hospital_id=:hid AND o.encounter_id=:eid AND r.verified_at IS NOT NULL
              AND NOT r.is_deleted AND NOT o.is_deleted ORDER BY r.verified_at DESC,r.id LIMIT 100
        """,
            hid=hid,
            eid=eid,
        ),
        "radiology": await rows(
            db,
            """
            SELECT o.modality,r.impression,r.findings,r.verified_at FROM public.radiology_reports r
            JOIN public.radiology_orders o ON o.id=r.order_id AND o.hospital_id=r.hospital_id
            WHERE o.hospital_id=:hid AND o.encounter_id=:eid AND r.verified_at IS NOT NULL
              AND NOT r.is_deleted AND NOT o.is_deleted ORDER BY r.verified_at DESC,r.id LIMIT 100
        """,
            hid=hid,
            eid=eid,
        ),
        "medication": await dose_options(db, hid, aid),
    }


async def settle_stay(db: AsyncSession, user: dict, aid: Any, *, post_only: bool = False):
    case = await lock_case(db, user["hospital_id"], aid)
    if not post_only and await has_credit(db, user["hospital_id"], aid):
        raise HTTPException(409, "Resolve remaining advances before settlement")
    if case["billing_stopped_at"] is not None:
        return {"id": aid}
    if await db.scalar(
        text("""
        SELECT EXISTS(SELECT FROM public.ot_schedules WHERE admission_id=:aid AND status IN ('SCHEDULED','IN_PROGRESS'))
    """),
        {"aid": aid},
    ):
        raise HTTPException(409, "Resolve outstanding surgery before closing the ledger")
    repriced = await rows(
        db,
        """
        WITH tariffs AS (
          SELECT service_code AS code,unit_price AS price,gst_percentage AS rate,hsn_sac_code AS hsn,0 AS priority
          FROM public.service_tariffs WHERE hospital_id=:hid AND is_active
          UNION ALL
          SELECT charge_code,price,0,NULL,1 FROM public.ipd_charge_tariffs WHERE hospital_id=:hid
        ), preferred AS (SELECT DISTINCT ON (code) * FROM tariffs ORDER BY code,priority)
        UPDATE public.bill_items i SET unit_price=t.price,tax_percent=t.rate,hsn_sac_code=t.hsn,
            total=(SELECT total FROM public.rcm_line_amounts(
              i.quantity,t.price,i.discount_percent,t.rate,i.tax_inclusive)),
            ipd_unpriced=false,updated_at=now()
        FROM preferred t WHERE i.hospital_id=:hid AND i.bill_id=:bid
          AND i.ipd_charge_code=t.code AND i.ipd_unpriced AND NOT i.is_deleted
        RETURNING i.id, i.unit_price
        """,
        hid=user["hospital_id"],
        bid=case["bill_id"],
    )
    if await db.scalar(
        text(
            "SELECT EXISTS(SELECT FROM public.bill_items WHERE bill_id=:bid AND ipd_unpriced AND NOT is_deleted)"
        ),
        {"bid": case["bill_id"]},
    ):
        raise HTTPException(409, "Configure missing charge tariffs before closing the ledger")
    stop = datetime.now(UTC)
    await close_stay(db, aid, stop)
    await run(
        db,
        "UPDATE public.ipd_cases SET billing_stopped_at=:stop WHERE admission_id=:aid",
        aid=aid,
        stop=stop,
    )
    await refresh_bill(db, aid)
    for item in repriced:
        await billing_audit(db, user["user_id"], "BillItemPricing", item["id"], {
            "unit_price": str(item["unit_price"]),
        })
    await audit(db, user, "IPDBillingClose", aid)
    return {"id": aid}


async def finalize_discharge(db: AsyncSession, user: dict, aid: Any, data: ipd.Discharge):
    hid = user["hospital_id"]
    # Source events lock the encounter before the admission. Discharge takes the same order.
    await run(db, """
        SELECT e.id FROM public.encounters e JOIN public.admissions a
          ON (a.hospital_id,a.encounter_id)=(e.hospital_id,e.id)
        WHERE a.hospital_id=:hid AND a.id=:aid FOR UPDATE OF e
    """, hid=hid, aid=aid)
    case = await lock_case(db, hid, aid)
    if await has_credit(db, hid, aid):
        raise HTTPException(409, "Resolve remaining advances before discharge")
    if case["billing_stopped_at"] is None:
        raise HTTPException(409, "Close inpatient billing before completing discharge")
    bill = await ledger(db, hid, aid)
    if not bill["settlement"]["ready"]:
        raise HTTPException(409, "Clear every payer balance before completing discharge")
    template = await one(
        db,
        "SELECT specialty,sections FROM public.discharge_templates WHERE id=:id AND hospital_id=:hid",
        "Discharge template not found",
        id=data.template_id,
        hid=hid,
    )
    sections = template["sections"]
    if isinstance(sections, str):
        sections = json.loads(sections)
    if set(sections) != set(data.sections) or not any(data.sections.values()):
        raise HTTPException(
            422, "Review all sections of the selected template before signing discharge"
        )
    await lock_bed(db, hid, case["bed_id"])
    now = datetime.now(UTC)
    payload = json.dumps(
        {"specialty": template["specialty"], "sections": data.sections}, ensure_ascii=False
    )
    result = await one(
        db,
        """
        INSERT INTO public.ipd_discharges(admission_id,template_id,summary_payload,discharge_type,billing_cleared,
                                         housekeeping_notified_at,discharged_at,finalized_by)
        VALUES (:aid,:tid,:payload,CAST(:kind AS discharge_type_enum),true,:at,:at,:uid) RETURNING id
    """,
        "Discharge could not be saved",
        aid=aid,
        tid=data.template_id,
        payload=encrypt_field(payload),
        kind=data.discharge_type,
        at=now,
        uid=user["user_id"],
    )
    await run(
        db,
        """
        UPDATE public.admissions SET status='DISCHARGED',actual_discharge=:at,
          discharge_type=CAST(:kind AS discharge_type_enum),updated_at=:at WHERE id=:aid
    """,
        at=now,
        kind=data.discharge_type,
        aid=aid,
    )
    await run(
        db,
        "UPDATE public.encounters SET status='DISCHARGED',end_time=:at,updated_at=:at WHERE id=:id",
        at=now,
        id=case["encounter_id"],
    )
    await audit(db, user, "IPDDischarge", result["id"], AuditAction.CREATE)
    return result


async def legacy_managed_case(db: AsyncSession, admission_id: str | None = None) -> bool:
    # Keep staged application deployments compatible until SQL has been applied.
    if not await db.scalar(text("SELECT to_regclass('public.ipd_cases') IS NOT NULL")):
        return False
    if admission_id is None:
        return True
    return bool(
        await db.scalar(
            text(
                "SELECT EXISTS(SELECT FROM public.ipd_cases WHERE admission_id=CAST(:id AS uuid))"
            ),
            {"id": admission_id},
        )
    )


async def reopen_stay(db: AsyncSession, user: dict, aid: Any):
    case = await lock_case(db, user["hospital_id"], aid)
    stop = case["billing_stopped_at"]
    if stop is not None:
        await run(
            db,
            """
            INSERT INTO public.ipd_bed_stays(admission_id,bed_id,started_at,bed_daily,nursing_daily)
            SELECT admission_id,bed_id,:stop,bed_daily,nursing_daily FROM public.ipd_bed_stays
            WHERE admission_id=:aid AND ended_at=:stop ORDER BY started_at DESC LIMIT 1
        """,
            aid=aid,
            stop=stop,
        )
        await run(
            db,
            "UPDATE public.ipd_cases SET billing_stopped_at=NULL WHERE admission_id=:aid",
            aid=aid,
        )
        await audit(db, user, "IPDBillingReopened", aid)
    return {"id": aid}


async def admission_identity(db: AsyncSession, hid: str, aid: Any):
    record = await one(
        db,
        """
        SELECT a.id,a.admission_date,p.registration_number,p.first_name,p.last_name
        FROM public.admissions a JOIN public.patients p ON (p.hospital_id,p.id)=(a.hospital_id,a.patient_id)
        WHERE a.hospital_id=:hid AND a.id=:aid AND NOT a.is_deleted AND NOT p.is_deleted
    """,
        "Admission not found",
        hid=hid,
        aid=aid,
    )
    record["full_name"] = " ".join(
        decrypt_field(record.pop(field)) for field in ("first_name", "last_name")
    )
    return record


async def telemetry_history(db: AsyncSession, hid: str, aid: Any):
    result = await rows(
        db,
        """
        SELECT recorded_at,bed_id,source,encrypted_readings,heart_rate,spo2,bp_systolic,
               bp_diastolic,resp_rate,temp_celsius
        FROM public.icu_telemetry_readings WHERE hospital_id=:hid AND admission_id=:aid
        ORDER BY recorded_at DESC,id LIMIT 100
    """,
        hid=hid,
        aid=aid,
    )
    for item in result:
        protected = item.pop("encrypted_readings")
        if protected:
            item.update(json.loads(decrypt_field(protected)))
    return result
