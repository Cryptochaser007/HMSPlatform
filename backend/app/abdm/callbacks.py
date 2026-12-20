"""ABDM provider callback and staff routes. Live exchange requires independent trust."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from functools import wraps
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm import m2_linking
from app.abdm.abha_service import abha_service
from app.abdm.callback_receipts import read_envelope, reserve_delivery
from app.abdm.care_context_linking import finish_link_request
from app.abdm.client import ABDMError, utc_timestamp_iso
from app.abdm.config import ABDMMode, get_abdm_settings
from app.abdm.hip_service import hip_service
from app.abdm.hiu_service import hiu_service
from app.core import database
from app.core.database import get_db
from app.core.dependencies import RateLimiter
from app.core.encryption import decrypt_field, encrypt_field
from app.core.rbac import Permission
from app.core.security import get_current_user, require_permissions
from app.core.tenant_context import current_hospital, tenant_cache_key
from app.models.tenant import Hospital

router = APIRouter(tags=["ABDM v3/v0.5 Webhooks (M1/M2/M3)"])
_gateway_callback_client = None


async def verify_gateway_callback_request(request: Request) -> None:
    """Require allowlisted source IP and an NHA-signed bearer JWT in live modes."""
    config = get_abdm_settings()
    if config.abdm_env == ABDMMode.MOCK:
        return
    path = request.url.path
    # Staff-initiated linking endpoints use normal HMS auth and are not gateway callbacks.
    if (path.endswith(("/hip/link/token", "/hip/link/carecontext", "/patient-share/queue", "/links/context/add"))):
        return
    client_ip = request.client.host if request.client else ""
    allowed = {part.strip() for part in config.abdm_gateway_allowed_ips.split(",") if part.strip()}
    if client_ip not in allowed:
        raise HTTPException(status_code=403, detail="ABDM gateway source IP is not allowed")
    if len(request.headers.getlist("authorization")) != 1:
        raise HTTPException(401, "One gateway bearer required", headers={"WWW-Authenticate": "Bearer"})
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=401, detail="ABDM gateway callback token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    global _gateway_callback_client
    if _gateway_callback_client is None or _gateway_callback_client.settings != config:
        from app.abdm.client import ABDMClient
        _gateway_callback_client = ABDMClient(config)
    try:
        await _gateway_callback_client._adapter.verify_gateway_jwt(token.strip())
    except ABDMError as exc:
        raise HTTPException(
            status_code=exc.http_status or 503,
            detail=exc.message,
            headers={"WWW-Authenticate": "Bearer"} if exc.http_status == 401 else None,
        ) from exc


async def get_callback_db(
    request: Request,
    _verified: None = Depends(verify_gateway_callback_request),
) -> AsyncGenerator[AsyncSession, None]:
    """Resolve an active facility before handling data. Never decode a gateway JWT as staff."""
    mode = get_abdm_settings().abdm_env
    action = request.scope["endpoint"].__name__
    if mode == ABDMMode.MOCK:
        if action != "v3_hip_patient_share":
            raise HTTPException(403, "Gateway callback requires a live environment")
        async with database.async_session_factory() as mock_db:
            await database.set_db_scope(mock_db, "")
            yield mock_db
            await mock_db.commit()
        return
    hiu = action.startswith("hiu_")
    header = "X-HIU-ID" if hiu else "X-HIP-ID"
    values = request.headers.getlist(header)
    if len(values) != 1 or not values[0].strip() or len(values[0]) > 100 or "," in values[0]:
        raise HTTPException(422, f"Callback requires one {header}")
    facility = values[0].strip()
    async with database.async_session_factory.begin() as db:
        await database.require_rls_runtime_role(db)
        await database.set_db_scope(db, "")
        await db.execute(text(
            "SELECT set_config('app.abdm_callback_hip_id', :hip_id, true), "
            "set_config('app.abdm_callback_hiu_id', :hiu_id, true), "
            "set_config('app.abdm_callback_mode', :mode, true)"
        ), {"hip_id": "" if hiu else facility, "hiu_id": facility if hiu else "", "mode": mode.value})
        hospitals = (await db.execute(select(
            Hospital.id.label("hospital_id"), Hospital.hip_id, Hospital.abdm_env,
            Hospital.hiu_id, Hospital.hfr_facility_id,
        ).where(
            (Hospital.hiu_id if hiu else Hospital.hip_id) == facility, Hospital.abdm_env == mode.value,
            Hospital.is_active.is_(True), Hospital.is_deleted.is_(False),
        ).limit(2))).mappings().all()
        if len(hospitals) != 1:
            raise HTTPException(status_code=403, detail="Callback hospital could not be resolved")

        hospital = dict(hospitals[0])
        await database.set_db_scope(db, str(hospital["hospital_id"]))
        token = current_hospital.set(hospital)
        try:
            yield db
        finally:
            current_hospital.reset(token)


def idempotent_webhook(fn):
    """Acknowledge only after a tenant-scoped transaction commits."""
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        if get_abdm_settings().abdm_env == ABDMMode.MOCK:
            return await fn(*args, **kwargs)
        body = kwargs["body"]
        request = kwargs["request"]
        db = kwargs["db"]
        delivery_id = read_envelope(request, body)
        body["requestId"] = delivery_id
        hospital = current_hospital.get()
        metadata = body.get("metaData") or {}
        if not isinstance(metadata, dict) or not hospital or (
            metadata.get("hipId") and metadata["hipId"] != hospital.get("hip_id")
        ):
            raise HTTPException(403, "Callback facility mismatch")
        try:
            fresh = await reserve_delivery(db, fn.__name__, delivery_id, body)
            if fresh and fn.__name__ == "hip_health_information_request":
                transaction_id = body.get("transactionId")
                if not isinstance(transaction_id, str) or not transaction_id.strip() or len(transaction_id) > 128:
                    raise HTTPException(422, "HIP transfer requires transactionId")
                transfer = {k: v for k, v in body.items() if k not in {"requestId", "request_id", "timestamp"}}
                fresh = await reserve_delivery(db, "hip_transfer", transaction_id, transfer)
            if fresh or fn.__name__ == "hiu_health_information_transfer":
                await fn(*args, **kwargs)
            elif fn.__name__ == "hip_consent_notify":
                await hip_service.acknowledge_consent(body, hospital["hip_id"])
            elif fn.__name__ == "hiu_consent_notify":
                await hiu_service.acknowledge_decision(body)
            if db.in_transaction():
                await db.commit()
            if fn.__name__ == "v3_hip_patient_share":
                kwargs["background_tasks"].add_task(abha_service.acknowledge_share, hospital, delivery_id)
            return {"status": "ACCEPTED", "timestamp": utc_timestamp_iso(), "details": {"duplicate": not fresh}}
        except ABDMError as exc:
            raise HTTPException(exc.http_status or 400, exc.message) from exc
        except (SQLAlchemyError, RedisError, OSError) as exc:
            raise HTTPException(503, "Callback storage unavailable") from exc
    return wrapped


class CallbackAck(BaseModel):
    status: str = "ACCEPTED"
    timestamp: str
    details: dict[str, Any] | None = None


class HIPAddContextsRequest(BaseModel):
    patient_id: str = Field(..., min_length=1, max_length=100)
    abha_address: str = Field(..., min_length=4, max_length=255)
    care_contexts: list[dict[str, str]] = Field(..., min_length=1)


class HIPLinkTokenRequest(BaseModel):
    patient_id: str = Field(..., min_length=1, max_length=100)
    abha_address: str = Field(..., min_length=4, max_length=255)


# =============================================================================
# M1: ABHA QR Scan & Share Counter Check-In
# =============================================================================


@router.post("/v3/hip/patient/share", status_code=200, dependencies=[Depends(RateLimiter(times=60, seconds=60))])
@router.post(
    "/v3/hip/patient-share",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(RateLimiter(times=60, seconds=60))],
)
@idempotent_webhook
async def v3_hip_patient_share(
    request: Request,
    background_tasks: BackgroundTasks,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> dict[str, Any]:
    """M1 ABHA QR Scan & Share webhook receiver for instant OPD counter check-in."""
    try:
        return await abha_service.handle_patient_share(db, body)
    except ABDMError as exc:
        raise HTTPException(status_code=exc.http_status or 400, detail=exc.message)


@router.get(
    "/v3/hip/patient-share/queue",
    dependencies=[Depends(require_permissions(Permission.PATIENT_READ.value))],
)
async def get_patient_share_queue(
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Fetch live ABHA QR Scan & Share OPD check-in queue."""
    items = await abha_service.list_share_queue(db)
    return {"items": items, "total": len(items)}


# =============================================================================
# M2: HIP Care Context Discovery & Linking
# =============================================================================


@router.post("/v3/hip/patient/care-context/discover", status_code=status.HTTP_202_ACCEPTED)
@router.post("/v0.5/care-contexts/discover", status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hip_care_contexts_discover(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """M2 HIP Discovery webhook: matches local patient and dispatches on-discover."""
    result = await hip_service.on_discover(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso(), details=result)


@router.post("/v3/hip/patient/care-context/on-discover", response_model=CallbackAck)
@router.post("/v0.5/care-contexts/on-discover", response_model=CallbackAck)
@router.post("/v0.5/patients/on-discover", response_model=CallbackAck)
async def on_discover_callback(body: dict[str, Any]) -> CallbackAck:
    """Gateway acknowledgement for on-discover."""
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hip/link/care-context/init", status_code=status.HTTP_200_OK)
@router.post("/v0.5/links/link/init", status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hip_link_init(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    await hip_service.on_link_init(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hip/link/care-context/on-init", response_model=CallbackAck)
@router.post("/v0.5/links/link/on-init", response_model=CallbackAck)
async def on_link_init_callback(body: dict[str, Any]) -> CallbackAck:
    """Gateway acknowledgement for on-init."""
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hip/link/care-context/confirm", status_code=status.HTTP_200_OK)
@router.post("/v0.5/links/link/confirm", status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hip_link_confirm(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    await hip_service.on_link_confirm(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hip/link/care-context/on-confirm", response_model=CallbackAck)
@router.post("/v0.5/links/link/on-confirm", response_model=CallbackAck)
async def on_link_confirm_callback(body: dict[str, Any]) -> CallbackAck:
    """Gateway acknowledgement for on-confirm."""
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post(
    "/v0.5/links/context/add",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_permissions(Permission.ABDM_LINK.value))],
)
async def hip_initiated_context_add(
    data: HIPAddContextsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """M2 HIP-initiated linking: push new encounter care contexts to patient's ABHA."""
    return await hip_link_care_context_v3(data, db, current_user)


@router.post("/v3/hip/link/token", dependencies=[Depends(require_permissions(Permission.ABDM_LINK.value))])
async def hip_link_token_request(
    data: HIPLinkTokenRequest,
    db: AsyncSession = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        patient = await m2_linking.verified_patient(db, data.patient_id, data.abha_address)
        return await hip_service.generate_link_token(
            patient_id=str(patient.id), abha_address=patient.abha_address, user_id=current_user["user_id"],
            demographics={"name": m2_linking.patient_name(patient), "gender": patient.gender.value[0],
                          "yearOfBirth": patient.date_of_birth.year,
                          **({"abhaNumber": int(patient.abha_id.replace("-", ""))} if patient.abha_id else {})},
        )
    except ABDMError as exc:
        raise HTTPException(status_code=exc.http_status or 400, detail=exc.message)


@router.post("/v3/hip/link/carecontext", dependencies=[Depends(require_permissions(Permission.ABDM_LINK.value))])
async def hip_link_care_context_v3(
    data: HIPAddContextsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        patient = await m2_linking.verified_patient(db, data.patient_id, data.abha_address)
        refs = [m2_linking.identifier(item.get("referenceNumber")) for item in data.care_contexts]
        visits = await m2_linking.contexts(db, patient, refs)
        groups = m2_linking.groups(str(patient.id), visits)
        if len(groups) != 1:
            raise HTTPException(422, "Link one record type at a time")
        token = await m2_linking.cached_token(patient)
        return await hip_service.hip_add_care_contexts(
            patient_id=str(patient.id), abha_address=patient.abha_address,
            care_contexts=groups[0]["careContexts"], link_access_token=token,
            user_id=current_user["user_id"], hi_type=groups[0]["hiType"],
        )
    except ABDMError as exc:
        raise HTTPException(status_code=exc.http_status or 400, detail=exc.message)


@router.post("/v3/hip/token/on-generate-token", response_model=CallbackAck)
@idempotent_webhook
async def hip_token_generated(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """Cache HIP linkToken delivered asynchronously by the gateway."""
    from app.core.redis_state import InMemoryRedisFallback, get_redis
    response = body.get("response")
    original = response.get("requestId") if isinstance(response, dict) else None
    if not isinstance(original, str) or not original:
        raise HTTPException(422, "Missing original token request ID")
    redis_client = await get_redis()
    if isinstance(redis_client, InMemoryRedisFallback):
        raise HTTPException(503, "Shared token store required")
    key = tenant_cache_key(f"abdm:hip:link-token-request:{original}")
    pending = await redis_client.get(key)
    if not pending:
        raise HTTPException(409, "No matching token request")
    expected = json.loads(decrypt_field(pending))
    if (body.get("abhaAddress", expected["address"] if body.get("error") else None) != expected["address"]
            or any(expected.get(k) != v for k, v in m2_linking.scope().items())):
        raise HTTPException(403, "Token request mismatch")
    link_token = body.get("linkToken")
    encrypted = ""
    if isinstance(link_token, str) and link_token.strip() and not body.get("error"):
        encrypted = encrypt_field(json.dumps({**expected, "token": link_token}))
    elif not body.get("error") or link_token:
        raise HTTPException(422, "Invalid token callback outcome")
    # Two deliveries with distinct envelope IDs may refer to the same pending request.
    consumed = await redis_client.eval("""
        if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
        if ARGV[2] ~= '' then redis.call('SET', KEYS[2], ARGV[2], 'EX', 1800) end
        return redis.call('DEL', KEYS[1])
    """, 2, key, tenant_cache_key(f"abdm:hip:link-token:{expected['patient']}"), pending, encrypted)
    if not consumed:
        raise HTTPException(409, "Token request already settled")
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/link/on_carecontext", response_model=CallbackAck)
async def hip_care_context_linked(
    request: Request, body: dict[str, Any], hip_id: str = Header(default="", alias="X-HIP-ID", max_length=100),
) -> CallbackAck:
    """Confirm the outbound request; the database makes each transition replay-safe."""
    if get_abdm_settings().abdm_env != ABDMMode.MOCK:
        if len(request.headers.getlist("x-hip-id")) != 1 or not hip_id.strip():
            raise HTTPException(422, "One HIP ID required")
        read_envelope(request, body)
    response = body.get("response")
    request_id = response.get("requestId") if isinstance(response, dict) else None
    try:
        request_id = str(UUID(str(request_id)))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid care context link response ID") from exc

    outcome = str(body.get("status", "")).upper()
    error = body.get("error")
    failed = (isinstance(error, dict) and bool(error.get("code"))) or outcome in ("FAILED", "FAILURE")
    if not failed and (outcome != "SUCCESS" or error):
        raise HTTPException(status_code=422, detail="Invalid care context link outcome")

    abha_address = body.get("abhaAddress")
    if abha_address is not None and (not isinstance(abha_address, str) or not abha_address.strip()):
        raise HTTPException(status_code=422, detail="Invalid care context link ABHA address")

    # The router verifies the gateway against this environment. A callback
    # accepted in MOCK can only settle a request dispatched in MOCK.
    await finish_link_request(
        request_id, hip_id, get_abdm_settings().abdm_env.value,
        succeeded=not failed, abha_address=abha_address,
    )
    return CallbackAck(timestamp=utc_timestamp_iso(), details={"requestId": request_id})


# =============================================================================
# M2: HIP Consent Notification & Encrypted Health Information Push
# =============================================================================


@router.post("/v3/consent/request/hip/notify", status_code=status.HTTP_200_OK)
@router.post("/v0.5/consents/hip/notify", status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hip_consent_notify(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """M2 HIP Consent Notification webhook with signature check and immutable artefact storage."""
    try:
        result = await hip_service.on_consent_notify(db, body)
        return CallbackAck(timestamp=utc_timestamp_iso(), details=result)
    except ABDMError as exc:
        raise HTTPException(status_code=exc.http_status or 400, detail=exc.message)


@router.post("/v0.5/consents/hip/on-notify", response_model=CallbackAck)
@router.post("/v0.5/consent-requests/on-notify", response_model=CallbackAck)
async def hip_consent_on_notify_callback(body: dict[str, Any]) -> CallbackAck:
    """Gateway acknowledgement for consent on-notify."""
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hip/health-information/request", status_code=status.HTTP_200_OK)
@router.post("/v0.5/health-information/hip/request", status_code=status.HTTP_202_ACCEPTED)
@router.post("/v0.5/health-information/request", status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hip_health_information_request(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """M2 HIP Health Info Request: builds FHIR R4 bundles, encrypts via Fidelius, pushes to HIU."""
    try:
        result = await hip_service.on_data_request(db, body)
        return CallbackAck(timestamp=utc_timestamp_iso(), details=result)
    except ABDMError as exc:
        raise HTTPException(status_code=exc.http_status or 400, detail=exc.message)


@router.post("/v0.5/health-information/hip/on-request", response_model=CallbackAck)
@router.post("/v0.5/health-information/notify", response_model=CallbackAck)
async def hip_health_info_ack(body: dict[str, Any]) -> CallbackAck:
    """Gateway acknowledgement for on-request / delivery notify."""
    return CallbackAck(timestamp=utc_timestamp_iso())


# =============================================================================
# M3: HIU Consent Callback & Decrypted Data Push Receiver
# =============================================================================


@router.post("/v3/hiu/consent/request/on-init", response_model=CallbackAck)
@idempotent_webhook
async def hiu_on_init(
    request: Request, body: dict[str, Any], db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    await hiu_service.on_init(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hiu/consent/request/on-status", response_model=CallbackAck)
@idempotent_webhook
async def hiu_on_status(
    request: Request, body: dict[str, Any], db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    await hiu_service.on_status(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hiu/health-information/on-request", response_model=CallbackAck)
@idempotent_webhook
async def hiu_on_request(
    request: Request, body: dict[str, Any], db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    await hiu_service.on_request(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hiu/consent/request/notify", status_code=status.HTTP_202_ACCEPTED)
@router.post("/v0.5/consents/hiu/notify", status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hiu_consent_notify(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """M3 HIU Consent Approval/Denial/Revocation webhook from Consent Manager."""
    await hiu_service.on_consent_hiu_notify(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/hiu/consent/on-fetch", response_model=CallbackAck)
@idempotent_webhook
async def hiu_consent_on_fetch(
    request: Request,
    body: dict[str, Any], db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """Persist signed consent artefacts returned by the v3 Consent Manager fetch."""
    await hiu_service.receive_artefact(db, body)
    return CallbackAck(timestamp=utc_timestamp_iso())


@router.post("/v3/health-information/transfer", response_model=CallbackAck, status_code=status.HTTP_202_ACCEPTED)
@router.post("/v0.5/health-information/transfer", response_model=CallbackAck, status_code=status.HTTP_202_ACCEPTED)
@idempotent_webhook
async def hiu_health_information_transfer(
    request: Request,
    body: dict[str, Any],
    db: AsyncSession = Depends(get_callback_db),
) -> CallbackAck:
    """Peer pushes require independent sender verification before decryption."""
    await hiu_service.transfer(db, body, await request.body(), request.headers)
    return CallbackAck(timestamp=utc_timestamp_iso())
