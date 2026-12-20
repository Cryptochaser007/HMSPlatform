"""HIU exchange. Each provider grant has its own signature, transfer, keys and lifetime."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm import callback_trust, m4_evidence
from app.abdm.client import ABDMClient, ABDMError, utc_timestamp_iso
from app.abdm.config import ABDM_ENDPOINTS, ABDMMode
from app.abdm.fidelius import FideliusKeyPair, generate_ephemeral_keypair
from app.abdm.m3_documents import receive_page
from app.abdm.m3_store import Grant, Page, Request, expire_due, retire, seal, unseal
from app.core.audit import AuditAction, AuditLogger
from app.core.tenant_context import current_hospital

TERMINAL = {"DENIED", "REVOKED", "EXPIRED", "FAILED"}
PURPOSE = {"code": "CAREMGT", "text": "Care Management"}


class ConsentNotification(BaseModel):
    consent_request_id: str
    status: str
    consent_artefact_id: str | None = None
    signature: str | None = None


class HealthData(BaseModel):
    care_context_reference: str
    bundle_data: dict[str, Any]


class ConsentRequest(BaseModel):
    model_config = {"extra": "forbid"}
    encounter_id: UUID
    purpose_code: Literal["CAREMGT"] = "CAREMGT"
    date_from: AwareDatetime
    date_to: AwareDatetime
    data_erase_at: AwareDatetime
    hi_types: list[Literal["OPConsultation", "Prescription", "DiagnosticReport", "DischargeSummary"]] = Field(
        min_length=1, max_length=4)

    @model_validator(mode="after")
    def bounds(self) -> ConsentRequest:
        now = datetime.now(UTC)
        if not (self.date_from < self.date_to <= now < self.data_erase_at <= now + timedelta(days=30)):
            raise ValueError("Choose a past record period and an expiry within 30 days")
        if len(set(self.hi_types)) != len(self.hi_types):
            raise ValueError("Duplicate record types")
        return self


def _id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or value.strip() != value:
        raise ABDMError("Invalid HIU reference", http_status=422)
    return value


def _reply(body: dict) -> str:
    response = body.get("response")
    return _id(response.get("requestId") if isinstance(response, dict) else None)


def _scope() -> tuple[UUID, str, str]:
    hospital = current_hospital.get()
    if not hospital or not hospital.get("hiu_id") or hospital["abdm_env"] not in {"SANDBOX", "PRODUCTION"}:
        raise ABDMError("Verified HIU facility required", http_status=403)
    return UUID(str(hospital["hospital_id"])), hospital["abdm_env"], hospital["hiu_id"]


def _requests():
    hid, mode, hiu = _scope()
    return select(Request).where(Request.hospital_id == hid, Request.mode == mode, Request.hiu_id == hiu)


async def _request(db: AsyncSession, condition: Any) -> Request:
    req = await db.scalar(_requests().where(condition).with_for_update())
    if not req:
        raise ABDMError("Unknown HIU request", http_status=403)
    return req


async def _pair(db: AsyncSession, condition: Any) -> tuple[Request, Grant]:
    statement = _requests().add_columns(Grant).join(Grant, Grant.request_id == Request.id).where(
        Grant.hospital_id == Request.hospital_id, condition).with_for_update()
    pair = (await db.execute(statement)).one_or_none()
    if not pair:
        raise ABDMError("Unknown HIU grant", http_status=403)
    return pair[0], pair[1]


async def _identity(db: AsyncSession, visit: UUID, doctor: UUID) -> dict:
    hid, _, _ = _scope()
    row = (await db.execute(text("""
        SELECT p.id::text AS patient, p.abha_address AS address, p.abha_id AS number,
               u.full_name AS name, u.registration_number AS registration
        FROM encounters e JOIN patients p ON p.id=e.patient_id AND p.hospital_id=e.hospital_id
        JOIN users u ON u.id=e.doctor_id AND u.hospital_id=e.hospital_id
        WHERE e.hospital_id=:hid AND e.id=:visit AND e.doctor_id=:doctor AND NOT e.is_deleted
        AND e.status='IN_PROGRESS' AND NOT p.is_deleted AND p.abha_kyc_status='VERIFIED'
        AND p.abha_verified_at IS NOT NULL AND u.role='DOCTOR' AND u.is_active AND NOT u.is_deleted
        AND u.is_verified
    """), {"hid": hid, "visit": visit, "doctor": doctor})).mappings().one_or_none()
    if not row or not all(v and v.strip() for v in row.values()):
        raise ABDMError("Assigned verified doctor and verified ABHA required", http_status=403)
    await m4_evidence.require_exchange(db, "HIU", {str(doctor)})
    return dict(row)


async def _active(db: AsyncSession, req: Request) -> dict:
    if req.state in TERMINAL or not req.identity_cipher or req.erase_at <= datetime.now(UTC):
        raise ABDMError("Inactive consent request", http_status=403)
    identity = await _identity(db, req.encounter_id, req.doctor_id)
    if unseal(req.identity_cipher) != identity:
        raise ABDMError("HIU identity changed", http_status=403)
    return identity


def _validate(req: Request, grant: Grant, identity: dict, signed: dict) -> tuple[dict, datetime]:
    trust = callback_trust.trusted_profile(ABDMMode(req.mode))
    detail, sig = signed.get("consentDetail"), signed.get("signature")
    if not trust or not trust.verify_peer:
        raise ABDMError("Consent trust unavailable", http_status=503)
    if not isinstance(detail, dict) or not isinstance(sig, str) or not trust.verify_grant(detail, sig):
        raise ABDMError("Invalid HIU signature", http_status=401)
    try:
        permission = detail["permission"]
        start = datetime.fromisoformat(permission["dateRange"]["from"])
        end = datetime.fromisoformat(permission["dateRange"]["to"])
        erase = datetime.fromisoformat(permission["dataEraseAt"])
        contexts = detail["careContexts"]
        allowed = (
            detail["consentId"] == grant.consent_id and detail["patient"]["id"] == identity["address"]
            and detail["hiu"]["id"] == req.hiu_id and _id(detail["hip"]["id"])
            and detail.get("consentRequestId", req.gateway_id) == req.gateway_id
            and detail["purpose"]["code"] == PURPOSE["code"] and permission["accessMode"] == "VIEW"
            and req.date_from <= start < end <= req.date_to and datetime.now(UTC) < erase <= req.erase_at
            and isinstance(detail["hiTypes"], list) and detail["hiTypes"]
            and set(detail["hiTypes"]) <= set(req.hi_types)
            and isinstance(contexts, list) and contexts
            and all(_id(c["careContextReference"]) and _id(c["patientReference"]) for c in contexts)
            and len({c["patientReference"] for c in contexts}) == 1
        )
    except (KeyError, TypeError, ValueError):
        raise ABDMError("Malformed HIU grant", http_status=422) from None
    if not allowed:
        raise ABDMError("Consent scope mismatch", http_status=403)
    return detail, erase


def _authorized(req: Request, grant: Grant, identity: dict) -> dict:
    if (grant.state != "GRANTED" or not grant.signed_cipher or req.state != "NOTIFIED"
            or grant.erase_at <= datetime.now(UTC)):
        raise ABDMError("Inactive grant", http_status=403)
    detail, erase = _validate(req, grant, identity, unseal(grant.signed_cipher))
    if grant.hip_id != detail["hip"]["id"] or erase != grant.erase_at:
        raise ABDMError("Grant binding mismatch", http_status=403)
    return detail


class HIUService:
    def __init__(self, client: ABDMClient | None = None) -> None:
        self.client = client or ABDMClient()

    async def _send(self, endpoint: str, request_id: str, data: dict) -> None:
        await self.client._make_request(
            method="POST", endpoint=ABDM_ENDPOINTS[endpoint],
            data={"requestId": request_id, "timestamp": utc_timestamp_iso(), **data},
            correlation_id=request_id,
        )

    async def create_consent_request(self, db: AsyncSession, data: ConsentRequest, actor: UUID) -> dict:
        hid, mode, hiu = _scope()
        trust = callback_trust.trusted_profile(self.client.mode)
        if (not trust or not trust.verify_peer or self.client.settings.abdm_env.value != mode
                or not callback_trust.trusted_recipient(self.client.mode, hiu, self.client.settings.callback_urls["hi_transfer"])):
            raise ABDMError("HIU trust unavailable", http_status=503)
        identity = await _identity(db, data.encounter_id, actor)
        req = Request(id=uuid4(), hospital_id=hid, mode=mode, hiu_id=hiu, doctor_id=actor,
                      patient_id=UUID(identity["patient"]), encounter_id=data.encounter_id,
                      identity_cipher=seal(identity), hi_types=data.hi_types, created_at=datetime.now(UTC),
                      date_from=data.date_from, date_to=data.date_to, erase_at=data.data_erase_at, state="PENDING")
        db.add(req)
        await db.flush()
        await AuditLogger().log(db, user_id=str(actor), action=AuditAction.CREATE,
                                entity_type="HIU_REQUEST", entity_id=str(req.id))
        await self._send("consent_request_init", str(req.id), {"consent": {
            "purpose": {**PURPOSE, "refUri": self.client.settings.callback_base_url + "/consent-purposes/CAREMGT"},
            "patient": {"id": identity["address"]}, "hiu": {"id": hiu},
            "requester": {"name": identity["name"], "identifier": {"type": "REGNO",
                          "value": identity["registration"], "system": "https://www.mciindia.org"}},
            "hiTypes": req.hi_types, "permission": {"accessMode": "VIEW",
                "dateRange": {"from": req.date_from.isoformat(), "to": req.date_to.isoformat()},
                "dataEraseAt": req.erase_at.isoformat(), "frequency": {"unit": "HOUR", "value": 1, "repeats": 0}},
        }})
        return {"request_id": str(req.id), "status": req.state}

    async def on_init(self, db: AsyncSession, body: dict) -> None:
        try:
            local_id = UUID(_reply(body))
        except ValueError:
            raise ABDMError("Invalid HIU initiation reference", http_status=422) from None
        req = await _request(db, Request.id == local_id)
        if req.state != "PENDING":
            raise ABDMError("Initiation already settled", http_status=409)
        if body.get("error"):
            req.state, req.identity_cipher = "FAILED", None
            return
        info = body.get("consentRequest")
        gateway_id = _id(info.get("id") if isinstance(info, dict) else None)
        if await db.scalar(_requests().where(Request.gateway_id == gateway_id)):
            raise ABDMError("Duplicate gateway request", http_status=409)
        req.gateway_id, req.state = gateway_id, "REQUESTED"

    async def refresh_status(self, db: AsyncSession, rid: UUID, actor: UUID) -> None:
        req = await _request(db, (Request.id == rid) & (Request.doctor_id == actor))
        await _active(db, req)
        if not req.gateway_id:
            raise ABDMError("Awaiting initiation", http_status=409)
        req.status_id = str(uuid4())
        await self._send("consent_request_status", req.status_id, {"consentRequestId": req.gateway_id})

    async def on_status(self, db: AsyncSession, body: dict) -> None:
        req = await _request(db, Request.status_id == _reply(body))
        info = body.get("consentRequest")
        if not isinstance(info, dict) or info.get("id") != req.gateway_id or body.get("error"):
            raise ABDMError("Unmatched HIU status", http_status=403)
        req.status_id = None
        status = info.get("status")
        if status in ("DENIED", "REVOKED", "EXPIRED"):
            await self._decide(db, req, status, [])
        elif status not in ("REQUESTED", "GRANTED", "PENDING"):
            raise ABDMError("Unknown HIU status", http_status=422)
        # A status response alone is never evidence of a grant.

    async def _decide(self, db: AsyncSession, req: Request, status: str, ids: list[str]) -> None:
        if req.state in TERMINAL:
            if status == req.state:
                return
            raise ABDMError("Consent already closed", http_status=409)
        grants = list((await db.scalars(select(Grant).where(
            Grant.request_id == req.id, Grant.hospital_id == req.hospital_id).with_for_update())).all())
        if status == "GRANTED":
            if not ids or req.state not in ("REQUESTED", "NOTIFIED"):
                raise ABDMError("Missing grant references", http_status=422)
            await _active(db, req)
            for cid in ids:
                if any(g.consent_id == cid for g in grants):
                    continue
                if await db.get(Grant, (req.hospital_id, cid)):
                    raise ABDMError("HIU grant already assigned", http_status=409)
                grant = Grant(hospital_id=req.hospital_id, request_id=req.id, consent_id=cid,
                              fetch_id=str(uuid4()), state="PENDING", erase_at=req.erase_at)
                db.add(grant)
                await db.flush()
                await self._send("consent_fetch", grant.fetch_id, {"consentId": cid})
            req.state = "NOTIFIED"
        else:
            if not ids or status == "DENIED":
                req.state, req.identity_cipher = status, None
            elif set(ids) - {g.consent_id for g in grants}:
                raise ABDMError("Unmatched HIU revocation", http_status=403)
            for g in grants:
                if (req.state in TERMINAL or g.consent_id in ids) and g.state not in TERMINAL:
                    await retire(db, g, status)
        await db.flush()

    async def on_consent_hiu_notify(self, db: AsyncSession, body: dict) -> None:
        info = body.get("notification")
        if not isinstance(info, dict) or body.get("error"):
            raise ABDMError("Invalid HIU notification", http_status=422)
        req = await _request(db, Request.gateway_id == _id(info.get("consentRequestId")))
        status = info.get("status")
        refs = info.get("consentArtefacts", [])
        if (status not in ("GRANTED", "DENIED", "REVOKED", "EXPIRED") or not isinstance(refs, list)
                or len(refs) > 100 or any(not isinstance(ref, dict) for ref in refs)):
            raise ABDMError("Invalid HIU decision", http_status=422)
        ids = [_id(ref.get("id")) for ref in refs]
        if "consentId" in info:
            ids.append(_id(info["consentId"]))
        if len(ids) != len(set(ids)):
            raise ABDMError("Duplicate consent IDs", http_status=422)
        await self._decide(db, req, status, ids)
        await db.commit()  # A lost ACK can never undo revocation or discard correlation.
        await self.acknowledge_decision(body)

    async def acknowledge_decision(self, body: dict) -> None:
        await self._send("consent_request_hiu_notify", str(uuid4()), {
            "acknowledgement": {"status": "OK", "consentRequestId": body["notification"]["consentRequestId"]},
            "response": {"requestId": body["requestId"]},
        })

    async def receive_artefact(self, db: AsyncSession, body: dict) -> None:
        req, grant = await _pair(db, Grant.fetch_id == _reply(body))
        if grant.state != "PENDING":
            raise ABDMError("Inactive HIU fetch", http_status=403)
        if body.get("error"):
            await retire(db, grant, "FAILED")
            return
        signed = body.get("consent")
        if signed is None:
            artefacts = body.get("consentArtefacts")
            if isinstance(artefacts, list) and len(artefacts) == 1:
                signed = artefacts[0]
        if not isinstance(signed, dict) or ("status" in signed and signed["status"] != "GRANTED"):
            raise ABDMError("Expected one signed grant", http_status=422)
        detail, erase = _validate(req, grant, await _active(db, req), signed)
        grant.hip_id, grant.erase_at, grant.state = detail["hip"]["id"], erase, "GRANTED"
        grant.signed_cipher = seal({"consentDetail": detail, "signature": signed["signature"]})
        await AuditLogger().log(db, action=AuditAction.UPDATE, entity_type="HIU_GRANT",
                                entity_id=str(req.id), new_value={"state": grant.state})

    async def fetch_health_info(self, db: AsyncSession, cid: str, visit: UUID, actor: UUID) -> dict:
        req, grant = await _pair(db, Grant.consent_id == cid)
        if req.doctor_id != actor or req.encounter_id != visit:
            raise ABDMError("HIU viewer mismatch", http_status=403)
        detail = _authorized(req, grant, await _active(db, req))
        if grant.received_at or (grant.key_expiry and grant.key_expiry > datetime.now(UTC)):
            raise ABDMError("Exchange already requested", http_status=409)
        if grant.page_count or grant.txn:
            raise ABDMError("Incomplete exchange expired. Request fresh consent", http_status=409)
        url = self.client.settings.callback_urls["hi_transfer"]
        if not callback_trust.trusted_recipient(self.client.mode, req.hiu_id, url):
            raise ABDMError("Unverified HIU receiver", http_status=503)
        pair = generate_ephemeral_keypair()
        grant.exchange_id, grant.txn = str(uuid4()), None
        grant.key_cipher = seal(asdict(pair))
        grant.key_expiry = min(datetime.fromisoformat(pair.expiry_iso), grant.erase_at)
        await db.flush()
        await self._send("hi_request", grant.exchange_id, {"hiRequest": {
            "consent": {"id": cid}, "dateRange": detail["permission"]["dateRange"],
            "dataPushUrl": url, "keyMaterial": pair.to_key_material(),
        }})
        return {"status": "REQUESTED", "request_id": grant.exchange_id}

    async def on_request(self, db: AsyncSession, body: dict) -> None:
        req, grant = await _pair(db, Grant.exchange_id == _reply(body))
        _authorized(req, grant, await _active(db, req))
        if grant.txn or not grant.key_cipher or not grant.key_expiry or grant.key_expiry <= datetime.now(UTC):
            raise ABDMError("Inactive exchange", http_status=409)
        if body.get("error"):
            grant.key_cipher = grant.exchange_id = grant.key_expiry = None
            return
        info = body.get("hiRequest")
        if not isinstance(info, dict) or info.get("sessionStatus") != "ACKNOWLEDGED":
            raise ABDMError("Invalid transfer acknowledgement", http_status=422)
        txn = _id(info.get("transactionId"))
        if await db.scalar(select(Grant).where(Grant.hospital_id == req.hospital_id, Grant.txn == txn)):
            raise ABDMError("Transaction already bound", http_status=409)
        grant.txn = txn

    async def transfer(self, db: AsyncSession, body: dict, raw: bytes, headers: Mapping[str, str]) -> None:
        trust = callback_trust.trusted_profile(self.client.mode)
        if not trust or not trust.verify_peer:
            raise ABDMError("Independent HIP verification unavailable", http_status=503)
        req, grant = await _pair(db, Grant.txn == _id(body.get("transactionId")))
        if not grant.hip_id or not trust.verify_peer(grant.hip_id, raw, headers):
            raise ABDMError("Unverified HIP delivery", http_status=401)
        identity = await _active(db, req)
        detail = _authorized(req, grant, identity)
        n, count = body.get("pageNumber"), body.get("pageCount")
        if (type(n) is not int or type(count) is not int or not 0 <= n < count <= 100
                or grant.page_count not in (None, count)):
            raise ABDMError("Invalid page bounds", http_status=422)
        key = (grant.hospital_id, grant.consent_id)
        digest = hashlib.sha256(json.dumps({k: v for k, v in body.items() if k not in ("timestamp", "requestId")},
                                           sort_keys=True).encode()).hexdigest()
        existing = await db.get(Page, (*key, n))
        pages = select(Page).where(Page.hospital_id == key[0], Page.consent_id == key[1])
        if existing:
            if existing.digest != digest:
                raise ABDMError("Conflicting transfer replay", http_status=409)
        else:
            if not grant.key_cipher or not grant.key_expiry or grant.key_expiry <= datetime.now(UTC):
                raise ABDMError("Transfer key expired", http_status=403)
            record = receive_page(body, FideliusKeyPair(**unseal(grant.key_cipher)), identity, detail)
            doc_hash = hashlib.sha256(record["bundle_id"].encode()).hexdigest()
            if await db.scalar(pages.where(Page.document_hash == doc_hash)):
                raise ABDMError("Duplicate document", http_status=409)
            grant.page_count = count
            db.add(Page(hospital_id=key[0], consent_id=key[1], page_no=n, digest=digest,
                        document_hash=doc_hash, record_cipher=seal(record)))
            await db.flush()
        stored = (await db.scalars(pages)).all()
        if len(stored) < count:
            return
        if not grant.received_at:
            grant.received_at, grant.key_cipher = datetime.now(UTC), None
            await AuditLogger().log(db, action=AuditAction.CREATE, entity_type="HIU_RECEIPT",
                                    entity_id=str(req.id), new_value={"pages": count})
        refs = sorted({unseal(p.record_cipher)["care_context_reference"] for p in stored if p.record_cipher})
        notice = {"consentId": grant.consent_id, "transactionId": grant.txn,
                  "doneAt": grant.received_at.isoformat(), "notifier": {"type": "HIU", "id": req.hiu_id},
                  "statusNotification": {"sessionStatus": "RECEIVED", "hipId": grant.hip_id,
                                         "statusResponses": [{"careContextReference": ref, "hiStatus": "OK"}
                                                             for ref in refs]}}
        await db.commit()
        await self._send("hi_notify", str(uuid4()), {"notification": notice})

    async def viewer(self, db: AsyncSession, visit: UUID, actor: UUID, records: bool) -> list[dict]:
        hid, _, _ = _scope()
        trust = callback_trust.trusted_profile(self.client.mode)
        if not trust or not trust.verify_peer or self.client.settings.abdm_env != self.client.mode:
            raise ABDMError("HIU trust unavailable", http_status=503)
        await expire_due(db, hid)
        identity = await _identity(db, visit, actor)
        rows = (await db.execute(_requests().add_columns(Grant).outerjoin(
            Grant, (Grant.request_id == Request.id) & (Grant.hospital_id == hid)
        ).where(Request.doctor_id == actor, Request.encounter_id == visit,
                Request.patient_id == UUID(identity["patient"])).order_by(Request.created_at.desc()))).all()
        result: list[dict] = []
        for req, grant in rows:
            if req.identity_cipher and unseal(req.identity_cipher) != identity:
                continue
            detail = None
            if grant and grant.state == "GRANTED":
                detail = _authorized(req, grant, identity)
            if records:
                if not detail or not grant or not grant.received_at:
                    continue
                pages = (await db.scalars(select(Page).where(
                    Page.hospital_id == hid, Page.consent_id == grant.consent_id,
                    Page.record_cipher.is_not(None)).order_by(Page.page_no))).all()
                if len(pages) == grant.page_count:
                    result.extend({**unseal(p.record_cipher), "erase_at": grant.erase_at.isoformat(),
                                   "consent_id": grant.consent_id} for p in pages if p.record_cipher)
                continue
            transfer = "READY"
            if grant and grant.received_at:
                transfer = "RECEIVED"
            elif grant and grant.key_cipher:
                transfer = "RECEIVING" if grant.txn else "REQUESTED"
            elif grant and (grant.page_count or grant.txn):
                transfer = "INCOMPLETE"
            result.append({"request_id": str(req.id), "consent_id": grant.consent_id if grant else None,
                           "status": grant.state if grant else req.state, "transfer": transfer,
                           "hip_id": grant.hip_id if grant else None, "purpose_text": PURPOSE["text"],
                           "hi_types": detail["hiTypes"] if detail else req.hi_types,
                           "date_range": detail["permission"]["dateRange"] if detail else {
                               "from": req.date_from.isoformat(), "to": req.date_to.isoformat()},
                           "erase_at": (grant.erase_at if grant else req.erase_at).isoformat()})
        if records and result:
            await AuditLogger().log(db, action=AuditAction.READ, user_id=str(actor), entity_type="HIU_VIEW",
                                    entity_id=str(visit), new_value={"documents": len(result)})
            result.sort(key=lambda r: datetime.fromisoformat(r["date"]), reverse=True)
        return result


hiu_service = HIUService()
