"""Hospital-local reporting. Invoice cohorts and cash movements use different clocks."""

import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from hashlib import md5
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text

IST = timezone(timedelta(hours=5, minutes=30))


def document_label(number: str) -> str:
    if re.search(r"(?i)[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", number):
        return "Legacy-" + md5(number.encode(), usedforsecurity=False).hexdigest()[:12]
    return number


def bounds(first: date | None, last: date | None):
    if first and last and first > last:
        raise HTTPException(422, "End date precedes start date")
    if last == date.max:
        raise HTTPException(422, "Invalid end date")
    return (
        datetime.combine(first, time.min, IST) if first else None,
        datetime.combine(last + timedelta(days=1), time.min, IST) if last else None,
    )


MOVEMENTS = """
WITH movement AS (
 SELECT payment_date AS at_time,payment_method::text AS mode,amount AS received,0::numeric AS returned
 FROM public.payments WHERE hospital_id=public.hms_current_hospital_id() AND NOT is_deleted
 AND payment_method::text <> 'ADVANCE' AND payment_date>=:start AND payment_date<:stop
 UNION ALL
 SELECT refunded_at,refund_method::text,0,amount FROM public.bill_refunds
 WHERE hospital_id=public.hms_current_hospital_id() AND refunded_at>=:start AND refunded_at<:stop
)
SELECT (at_time AT TIME ZONE 'Asia/Kolkata')::date AS day,mode,sum(received) AS received,
 sum(returned) AS refunded FROM movement GROUP BY 1,2 ORDER BY 1,2
"""
COHORT = """
WITH cohort AS (
 SELECT b.id,b.patient_id,b.total_amount,b.discount_amount,b.bill_type,
 (b.created_at AT TIME ZONE 'Asia/Kolkata')::date AS day,
 coalesce((SELECT sum(p.amount) FROM public.payments p WHERE p.hospital_id=b.hospital_id
   AND p.bill_id=b.id AND NOT p.is_deleted),0)
 -coalesce((SELECT sum(r.amount) FROM public.bill_refunds r WHERE r.hospital_id=b.hospital_id
   AND r.bill_id=b.id),0) AS paid
 FROM public.bills b WHERE b.hospital_id=public.hms_current_hospital_id() AND NOT b.is_deleted
 AND b.payment_status<>'CANCELLED' AND b.created_at>=:start AND b.created_at<:stop
)
"""


def totals(rows: Any) -> dict[str,Any]:
    modes: dict[str, Any] = defaultdict(lambda: {"received": Decimal(0), "refunded": Decimal(0)})
    for r in rows:
        for k in ("received", "refunded"):
            modes[r["mode"]][k] += r[k]
    gross = sum((m["received"] for m in modes.values()), Decimal(0))
    refunds = sum((m["refunded"] for m in modes.values()), Decimal(0))
    return {
        "received": gross,
        "refunds": refunds,
        "net_collections": gross - refunds,
        "modes": [
            dict(
                mode=k,
                **v,
                net=v["received"] - v["refunded"],
                percentage=round(100 * v["received"] / gross, 2) if gross else 0,
            )
            for k, v in modes.items()
        ],
    }


async def report(db, first: date, last: date, interval: str = "day", eod: bool = False):
    start, stop = bounds(first, last)
    args = {"start": start, "stop": stop}
    moves = (await db.execute(text(MOVEMENTS), args)).mappings().all()
    result = totals(moves)
    advances = (await db.execute(text("""
        WITH changes AS (
          SELECT method,received_at AS event_time,amount AS deposit,0 AS applied,0 AS returned
          FROM public.ipd_advances WHERE hospital_id=public.hms_current_hospital_id() AND received_at<:stop
          UNION ALL
          SELECT a.method,m.recorded_at,0,CASE WHEN m.kind='APPLY' THEN m.amount ELSE 0 END,
                 CASE WHEN m.kind='REFUND' THEN m.amount ELSE 0 END
          FROM public.ipd_advance_movements m JOIN public.ipd_advances a
            ON (a.hospital_id,a.request_id)=(m.hospital_id,m.advance_id)
          WHERE m.hospital_id=public.hms_current_hospital_id() AND m.recorded_at<:stop
        )
        SELECT method,coalesce(sum(deposit-applied-returned) FILTER(WHERE event_time<:start),0) AS opening,
          coalesce(sum(deposit) FILTER(WHERE event_time>=:start),0) AS received,
          coalesce(sum(applied) FILTER(WHERE event_time>=:start),0) AS applied,
          coalesce(sum(returned) FILTER(WHERE event_time>=:start),0) AS refunded,
          sum(deposit-applied-returned) AS closing
        FROM changes GROUP BY method ORDER BY method
    """), args)).mappings()
    result["advances"] = [dict(row) for row in advances]
    result["net_funds"] = result["net_collections"] + sum(
        (a["received"] - a["refunded"] for a in result["advances"]), Decimal(0)
    )
    if eod:
        return result
    daily = (
        (
            await db.execute(
                text(
                    COHORT
                    + """
    SELECT day,sum(total_amount) billed,sum(discount_amount) discounts,
    sum(greatest(total_amount-paid,0)) due,sum(paid) paid FROM cohort GROUP BY day
    """
                ),
                args,
            )
        )
        .mappings()
        .all()
    )
    patients = await db.scalar(text(COHORT + "SELECT count(DISTINCT patient_id) FROM cohort"), args)
    departments = (
        (
            await db.execute(
                text(
                    COHORT
                    + """
    SELECT coalesce(nullif(i.rcm_department,''),c.bill_type::text) department,
      sum(CASE WHEN i.is_package_included THEN 0 ELSE i.total END) amount,
      sum(CASE WHEN i.is_package_included THEN i.quantity*i.unit_price ELSE 0 END) waived
    FROM cohort c JOIN public.bill_items i ON i.bill_id=c.id AND i.hospital_id=public.hms_current_hospital_id()
    WHERE NOT i.is_deleted GROUP BY 1 ORDER BY 2 DESC
    """
                ),
                args,
            )
        )
        .mappings()
        .all()
    )
    trend: dict[date, Any] = defaultdict(
        lambda: {"billed": Decimal(0), "collected": Decimal(0), "refunds": Decimal(0)}
    )

    def bucket(d):
        if interval == "month":
            return d.replace(day=1)
        if interval == "week":
            return d - timedelta(days=d.weekday())
        return d

    aging = {"week": Decimal(0), "month": Decimal(0), "older": Decimal(0)}
    today = datetime.now(IST).date()
    for r in daily:
        trend[bucket(r["day"])]["billed"] += r["billed"]
        age = (today - r["day"]).days
        aging["week" if age <= 7 else "month" if age <= 30 else "older"] += r["due"]
    for m in moves:
        point = trend[bucket(m["day"])]
        point["collected"] += m["received"]
        point["refunds"] += m["refunded"]
    billed = sum((r["billed"] for r in daily), Decimal(0))
    paid = sum((r["paid"] for r in daily), Decimal(0))
    result.update(
        gross_billed=billed,
        pending_receivables=sum(aging.values()),
        discounts=sum(r["discounts"] for r in daily)+sum(r["waived"] for r in departments),
        patient_count=patients,
        cohort_paid=paid,
        arpp=round(billed / patients, 2) if patients else 0,
        collection_rate=round(100 * paid / billed, 2) if billed else 0,
        aging=aging,
        departments=[dict(d) for d in departments],
        trend=[dict(day=d, **v) for d, v in sorted(trend.items())],
    )
    return result
