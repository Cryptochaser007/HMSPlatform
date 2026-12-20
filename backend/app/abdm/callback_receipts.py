"""Durable callback replay barrier in the hospital's clinical transaction."""
import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.tenant_context import current_hospital


def read_envelope(request: Request, body: dict[str, Any]) -> str:
    """Separate the gateway's delivery ID from transactionId and response.requestId."""
    ids = request.headers.getlist("request-id")
    if len(ids) != 1 or not ids[0].strip() or len(ids[0]) > 128 or "," in ids[0]:
        raise HTTPException(422, "One gateway REQUEST-ID required")
    delivery_id = ids[0].strip()
    if any(body[key] != delivery_id for key in ("requestId", "request_id") if key in body):
        raise HTTPException(422, "Conflicting callback request IDs")
    timestamps = request.headers.getlist("timestamp")
    try:
        if len(timestamps) != 1:
            raise ValueError
        stamp = datetime.fromisoformat(timestamps[0])
        if stamp.tzinfo is None or abs((datetime.now(UTC) - stamp).total_seconds()) > 300:
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "Missing, stale or invalid callback timestamp") from exc
    return delivery_id


async def reserve_delivery(db: AsyncSession, operation: str, delivery_id: str, body: dict[str, Any]) -> bool:
    hospital = current_hospital.get()
    if not hospital:
        raise HTTPException(403, "Hospital scope required")
    identity = [str(hospital["hospital_id"]), hospital["abdm_env"], operation, delivery_id]
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    try:
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except ValueError as exc:
        raise HTTPException(422, "Invalid callback content") from exc
    # Do not persist a plain digest of a low-entropy mobile challenge.
    body_digest = (hmac.new(get_settings().SECRET_KEY.encode(), b"m2-receipt:" + encoded, hashlib.sha256)
                   if operation == "hip_link_confirm" else hashlib.sha256(encoded))
    params = {"hospital": identity[0], "mode": identity[1], "event": operation,
              "key": digest, "digest": body_digest.hexdigest()}
    locked = await db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"), params)
    if not locked:
        raise HTTPException(503, "Delivery in progress", headers={"Retry-After": "2"})
    previous = await db.scalar(text("""
        SELECT body_hash FROM public.abdm_callback_receipts
        WHERE hospital_id=:hospital AND mode=:mode AND operation=:event AND request_hash=:key
    """), params)
    if previous:
        if previous != params["digest"]:
            raise HTTPException(409, "Conflicting callback replay")
        return False
    await db.execute(text("""
        INSERT INTO public.abdm_callback_receipts(hospital_id,mode,operation,request_hash,body_hash)
        VALUES (:hospital,:mode,:event,:key,:digest)
    """), params)
    return True
