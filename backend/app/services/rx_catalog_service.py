"""Indexed global medicine lookup and fresh, tenant-bound pharmacy availability."""

import hashlib
import json
import re
import unicodedata
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.redis_state import get_redis
from app.schemas.rx_catalog import TemplateSave

VISIBLE = """
    (d.hospital_id IS NULL OR d.hospital_id=:hospital)
    AND d.is_active AND NOT d.is_deleted AND d.cdci_type <> 'SUBSTANCE'
"""
FORMULARY = "(d.is_hospital_formulary OR d.hospital_id IS NOT NULL)"
LIVE_FORMULARY = f"({FORMULARY} OR s.qty IS NOT NULL)"
STOCK = """
    SELECT drug_id, sum(quantity_in_stock) AS qty, max(reorder_level) AS low_threshold, min(mrp) AS mrp
    FROM public.drug_inventory WHERE :inhouse AND hospital_id=:hospital AND NOT is_deleted
        AND quantity_in_stock>0 AND expiry_date>CURRENT_DATE
    GROUP BY drug_id
"""
# A legacy import joined numerator and denominator with "+". Only use
# a ratio copied verbatim from a single-strength source label, never infer it.
LABEL_STRENGTH = r"""CASE WHEN d.name LIKE '%/%' AND d.name NOT LIKE '%+%'
    AND d.name NOT ILIKE '% and %' AND d.strength NOT LIKE '%/%'
    AND (d.strength NOT LIKE '%+%' OR d.strength ~* '[0-9][ ]*ml$')
    THEN coalesce(substring(d.name FROM
        '(?i)(?:^|[^0-9.,])((?:[0-9]+[.])?[0-9]+[ ]*(mcg|mg|g|iu|units?)[ ]*/[ ]*(?:(?:[0-9]+[.])?[0-9]+[ ]*)?ml)\M'),
        d.strength) ELSE d.strength END"""
MEDICINE = f"""
    d.id,d.name,d.generic_name,d.brand_name,d.substance_name,{LABEL_STRENGTH} AS strength,d.drug_type,d.dose_form,
    d.route_of_administration,d.snomed_ct_code,{LIVE_FORMULARY} AS is_hospital_formulary,
    coalesce(s.qty,0) AS available_qty,s.mrp,
    CASE WHEN s.qty IS NULL THEN 'EXTERNAL_RX'
         WHEN s.qty<=s.low_threshold THEN 'LOW_STOCK' ELSE 'IN_STOCK' END AS stock_status
"""
CANDIDATE_LIMIT = 160


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).lower().split())


def escape_like(value: str) -> str:
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def conditions(value: str) -> tuple[str, str]:
    columns = ["d.name", "d.generic_name", "d.substance_name"]
    if value.isascii() and value.isdigit() and len(value) >= 6:
        return "d.snomed_ct_code=:query", "CAST(0 AS real)"
    if len(value) < 3:
        prefixes = [f"lower({column}) LIKE :prefix ESCAPE '!'" for column in columns]
        return " OR ".join(prefixes), "CAST(0 AS real)"
    matches = [f"({column} % :query OR {column} ILIKE :contains ESCAPE '!')" for column in columns]
    scores = ", ".join(f"similarity({column},:query)" for column in columns)
    return " OR ".join(matches), f"greatest({scores})"


async def fetch(db: AsyncSession, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in (await db.execute(text(sql), params)).mappings()]


async def pharmacy_mode(db: AsyncSession, hospital: str) -> bool:
    return bool(await db.scalar(text("SELECT has_inhouse_pharmacy FROM public.hospitals WHERE id=:hospital"),
                                {"hospital": hospital}))


# Match explicit labelled strengths only. Never convert units, infer doses or
# equate a single ingredient with a combination or a concentration.
_AMOUNT = r"(?:[0-9]+(?:[.][0-9]+)?|[.][0-9]+)"
_UNIT = r"(?:mcg|μg|ug|mg|ng|kg|g|ml|l|iu|units?|%)"
_STRENGTH = re.compile(
    rf"(?<![\d.,]){_AMOUNT}\s*{_UNIT}(?:\s*/\s*(?:{_AMOUNT}\s*)?{_UNIT})?(?!\w)"
)


def strength_key(value: str) -> str:
    return re.sub(r"\s+", "", value).replace("μg", "mcg")


def split_strength(value: str) -> tuple[str, str, str]:
    found = list(_STRENGTH.finditer(value))
    if not found:
        return value, "", ""
    first, last = found[0], found[-1]
    name, rest = value[:first.start()].strip(), value[last.end():].strip()
    if not name:
        name, rest = rest, ""
    if len(name) < 2 or rest.startswith(("/", "+")):
        raise HTTPException(422, "Enter the medicine name and complete strength with units.")
    return name, strength_key(value[first.start():last.end()]), rest


async def search_mode(db: AsyncSession, hospital: str) -> bool:
    # Resolve mode and transaction-local pg_trgm search path in one round trip.
    return bool(await db.scalar(text("""
        SELECT has_inhouse_pharmacy, set_config('search_path','pg_catalog,public,extensions',true)
        FROM public.hospitals WHERE id=:hospital
    """), {"hospital": hospital}))


async def search(
    db: AsyncSession, hospital: str, query: str, in_stock: bool, limit: int,
    *, actor: str | None = None, inhouse: bool | None = None, quick: bool = False,
) -> list[dict]:
    original = query
    query = normalize(query)
    if len(query) < 2 or not any(ch.isalnum() for ch in query):
        raise HTTPException(422, "Enter at least two characters to search for a medicine")
    query, strength, form = split_strength(query)
    if inhouse is None:
        inhouse = await search_mode(db, hospital)
    in_stock = bool(inhouse and in_stock)
    match, score = conditions(query)
    params: dict[str, Any] = {"hospital": hospital, "query": query,
                              "prefix": escape_like(query) + "%", "contains": "%" + escape_like(query) + "%"}
    # Cache catalog candidates only. Availability and inventory-based ordering are read on every request.
    key = f"rx:search:{hospital}:{hashlib.sha256(query.encode()).hexdigest()}:{int(in_stock)}"
    # Bound common autocomplete reads on existing name indexes. Full searches
    # retain fuzzy and substance matching, including on an empty prefix result.
    ids = None
    if quick and not in_stock and query.isascii() and query.isalpha():
        start = query.capitalize()
        stop = start[:-1] + chr(ord(start[-1]) + 1)
        sql = " UNION ".join(
            # Apply LIKE after LIMIT. Combining it with the range under RLS
            # can force a bitmap scan of thousands of generic product rows.
            f"""SELECT hit.id FROM (
                    SELECT d.id, d.{field} AS label FROM public.drugs d WHERE {VISIBLE}
                    AND d.{field} >= :start AND d.{field} < :stop
                    ORDER BY d.{field} LIMIT :window_size
                ) hit WHERE hit.label LIKE :pattern"""
            for field in ("name", "generic_name")
        )
        hits = await fetch(db, sql, hospital=hospital, start=start, stop=stop,
                           pattern=start + "%", window_size=max(20, limit))
        ids = [hit["id"] for hit in hits] or None
    prefix_hits = bool(ids)
    cache = None if in_stock or prefix_hits else await get_redis()
    try:
        raw = await cache.get(key) if cache else None
        if raw is not None:
            cached = json.loads(raw)
            if isinstance(cached, list) and len(cached) <= CANDIDATE_LIMIT:
                ids = [UUID(value) for value in cached if isinstance(value, str)]
    except (RedisError, ValueError, TypeError):
        pass
    if ids is None:
        result = [] if in_stock else await fetch(
            db, "SELECT id FROM public.rx_catalog_candidates(:query)", query=query,
        )
        ids = [row["id"] for row in result]
        try:
            if cache and ids:
                await cache.set(key, json.dumps([str(identifier) for identifier in ids]), ex=60)
        except RedisError:
            pass
    # Apply the strength constraint to every source before ranking and pagination.
    # Candidate IDs can be shared across strengths. Availability is always live.
    strength_filter = ""
    if strength:
        strength_filter = f"""
            AND replace(replace(replace(lower({LABEL_STRENGTH}),' ',''),'μg','mcg'),'µg','mcg')=:strength
            AND (d.name ILIKE :contains ESCAPE '!' OR d.generic_name ILIKE :contains ESCAPE '!'
                 OR d.substance_name ILIKE :contains ESCAPE '!' OR d.brand_name ILIKE :contains ESCAPE '!')
            AND (d.name ILIKE :form ESCAPE '!' OR d.generic_name ILIKE :form ESCAPE '!'
                 OR d.dose_form ILIKE :form ESCAPE '!' OR d.drug_type::text ILIKE :form ESCAPE '!')
        """
        params.update(strength=strength, form="%" + escape_like(form) + "%")
    rows = await fetch(db, f"""
        WITH stock AS MATERIALIZED ({STOCK}), favorites AS MATERIALIZED (
            SELECT drug_id FROM public.doctor_favorite_drugs WHERE hospital_id=:hospital AND doctor_id=:actor
        ),
        candidates AS (
            SELECT unnest(CAST(:ids AS uuid[])) AS id
            UNION
            SELECT d.id FROM stock s JOIN public.drugs d ON d.id=s.drug_id
                WHERE {VISIBLE} AND ({match})
            UNION
            SELECT d.id FROM favorites f JOIN public.drugs d ON d.id=f.drug_id
                WHERE {VISIBLE} AND ({match})
        )
        SELECT {MEDICINE},f.drug_id IS NOT NULL AS is_doctor_favorite
        FROM candidates c JOIN public.drugs d ON d.id=c.id LEFT JOIN stock s ON s.drug_id=d.id
        LEFT JOIN favorites f ON f.drug_id=d.id
        WHERE {VISIBLE} AND (NOT :in_stock OR s.qty IS NOT NULL)
        {strength_filter}
        ORDER BY (s.qty IS NOT NULL) DESC,(f.drug_id IS NOT NULL) DESC,
                 {score} DESC,lower(d.name) LIKE :prefix ESCAPE '!' DESC,d.name,d.id
        LIMIT :limit
    """, **params, ids=ids, in_stock=in_stock, limit=limit, actor=actor, inhouse=inhouse)
    if prefix_hits and not rows:
        return await search(db, hospital, original, in_stock, limit, actor=actor, inhouse=inhouse)
    return rows


async def suggestions(
    db: AsyncSession, hospital: str, actor: str, code: str | None, query: str | None,
) -> list[dict]:
    match = "t.icd10_code=:code" if code else "lower(t.diagnosis_name) LIKE :pattern ESCAPE '!'"
    return await fetch(db, f"""
        WITH stock AS MATERIALIZED ({STOCK}), preferred AS (
            SELECT DISTINCT ON (t.icd10_code,t.drug_id) t.*,
                CASE WHEN t.doctor_id IS NOT NULL THEN 0 WHEN t.hospital_id IS NOT NULL THEN 1 ELSE 2 END AS priority
            FROM public.diagnosis_rx_templates t JOIN public.drugs d ON d.id=t.drug_id
            WHERE {VISIBLE} AND t.is_active AND ({match})
              AND (t.hospital_id IS NULL OR t.hospital_id=:hospital)
              AND (t.doctor_id IS NULL OR t.doctor_id=:actor)
            ORDER BY t.icd10_code,t.drug_id,priority,t.id
        )
        SELECT {MEDICINE},t.id AS template_id,t.icd10_code,t.diagnosis_name,
               (ARRAY['PERSONAL','HOSPITAL','SYSTEM'])[t.priority+1] AS source,
               t.default_dosage,t.default_frequency,t.default_duration_days,t.route,t.instructions
        FROM preferred t JOIN public.drugs d ON d.id=t.drug_id LEFT JOIN stock s ON s.drug_id=t.drug_id
        ORDER BY t.priority,t.icd10_code,d.name,t.id LIMIT 60
    """, hospital=hospital, actor=actor, code=code, pattern="%" + escape_like(normalize(query or "")) + "%",
        inhouse=await pharmacy_mode(db, hospital))


async def favorite(db: AsyncSession, hospital: str, actor: str, drug: UUID, enabled: bool) -> None:
    if enabled:
        if not await fetch(db, f"SELECT d.id FROM public.drugs d WHERE {VISIBLE} AND d.id=:drug",
                           hospital=hospital, drug=drug):
            raise HTTPException(404, "Medicine is unavailable")
        await db.execute(text("""
            INSERT INTO public.doctor_favorite_drugs(hospital_id,doctor_id,drug_id)
            VALUES(:hospital,:actor,:drug) ON CONFLICT DO NOTHING
        """), {"hospital": hospital, "actor": actor, "drug": drug})
    else:
        await db.execute(text("""
            DELETE FROM public.doctor_favorite_drugs WHERE hospital_id=:hospital AND doctor_id=:actor AND drug_id=:drug
        """), {"hospital": hospital, "actor": actor, "drug": drug})


async def save_template(db: AsyncSession, hospital: str, actor: str, role: str, data: TemplateSave) -> dict:
    if role not in {"DOCTOR", "HOSPITAL_ADMIN"}:
        raise HTTPException(403, "Only doctors and hospital administrators can save diagnosis templates")
    selected = {item.drug_id for item in data.items}
    if len(selected) != len(data.items):
        raise HTTPException(422, "Save each medicine at most once in a diagnosis template")
    found = await fetch(db, f"""
        SELECT d.id FROM public.drugs d WHERE {VISIBLE} AND d.id=ANY(CAST(:ids AS uuid[]))
    """, hospital=hospital, ids=list(selected))
    if {row["id"] for row in found} != selected:
        raise HTTPException(404, "A selected medication is unavailable")
    saved = []
    for item in data.items:
        result = await fetch(db, """
            INSERT INTO public.diagnosis_rx_templates(hospital_id,doctor_id,icd10_code,diagnosis_name,drug_id,
                default_dosage,default_frequency,default_duration_days,route,instructions)
            VALUES (:hospital,:doctor,:code,:diagnosis,:drug_id,:default_dosage,:default_frequency,
                :default_duration_days,:route,:instructions)
            ON CONFLICT (hospital_id,doctor_id,icd10_code,drug_id) DO UPDATE SET
                diagnosis_name=excluded.diagnosis_name,default_dosage=excluded.default_dosage,
                default_frequency=excluded.default_frequency,default_duration_days=excluded.default_duration_days,
                route=excluded.route,instructions=excluded.instructions,is_active=true,updated_at=now()
            RETURNING id
        """, hospital=hospital, doctor=actor if role == "DOCTOR" else None, code=data.icd10_code,
            diagnosis=data.diagnosis_name, **item.model_dump())
        saved.append(result[0]["id"])
    await (await get_audit_logger()).log(
        db, user_id=actor, action=AuditAction.UPDATE, entity_type="DiagnosisRxTemplate", entity_id=str(saved[0]),
        new_value={"template_count": len(saved), "scope": "personal" if role == "DOCTOR" else "hospital"},
    )
    return {"template_ids": saved}
