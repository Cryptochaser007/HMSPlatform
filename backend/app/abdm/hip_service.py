"""
HIPService – ABDM v3/v0.5 Milestone 2 (M2) Health Information Provider Engine.

Local HIP workflows requiring independent verification before enablement:
  1. Care Context Discovery (`/v0.5/care-contexts/discover` -> `on-discover`)
  2. User-Initiated Care Context Linking (`link/init` -> `on-init`, `confirm` -> `on-confirm`)
  3. HIP-Initiated Linking (`/v0.5/links/context/add`)
  4. Consent Notification Webhook (`/v0.5/consents/hip/notify` -> `on-notify`) with signature check
  5. Health Information Request & Fidelius-Encrypted FHIR R4 Push
     (`/v0.5/health-information/hip/request` -> `on-request` -> `dataPushUrl` -> `/v0.5/health-information/notify`)
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm import callback_trust, m2_delivery, m2_linking, m4_evidence
from app.abdm.care_context_linking import finish_link_request, stage_link_request
from app.abdm.client import ABDMClient, ABDMError, utc_timestamp_iso
from app.abdm.config import ABDM_ENDPOINTS, ABDMMode
from app.abdm.fidelius import (
    generate_ephemeral_keypair,
)
from app.core.encryption import decrypt_field, encrypt_field
from app.core.tenant_context import current_hospital, tenant_cache_key
from app.utils.fhir import (
    build_condition_resource,
    build_diagnostic_report_bundle,
    build_diagnostic_report_resource,
    build_discharge_summary_bundle,
    build_encounter_resource,
    build_medication_request,
    build_observation_resource,
    build_op_consult_bundle,
    build_organization_resource,
    build_patient_resource,
    build_practitioner_resource,
    build_prescription_bundle,
)


@dataclass(frozen=True)
class HIPRecordScope:
    hospital_id: str
    patient_abha: str
    date_from: datetime
    date_to: datetime
    data_erase_at: datetime
    patient_reference: str | None = None


def _consent_timestamp(value: Any) -> datetime:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(parsed, datetime) or parsed.utcoffset() is None:
        raise ValueError("Consent timestamps must include a timezone")
    return parsed


def _consent_denied() -> ABDMError:
    return ABDMError("Request is outside verified HIP consent", "ABDM-FHIR-CONSENT", 403)


def _care_context_reference(context: Any) -> str | None:
    if isinstance(context, dict):
        reference = context.get("careContextReference") or context.get("referenceNumber")
        if isinstance(reference, str) and reference.strip():
            return reference
    return None


def _has_consent_scope(patient: Any, contexts: Any, types: Any) -> bool:
    return bool(
        isinstance(patient, str) and patient.strip()
        and isinstance(contexts, list) and contexts and all(_care_context_reference(context) for context in contexts)
        and isinstance(types, list) and types and all(isinstance(hi_type, str) and hi_type.strip() for hi_type in types)
    )


class CareContext(BaseModel):
    referenceNumber: str = Field(..., alias="reference_number")
    display: str

    model_config = {"populate_by_name": True}


class DiscoverRequest(BaseModel):
    request_id: str = Field(..., alias="requestId")
    transaction_id: str = Field(..., alias="transactionId")
    patient: dict[str, Any]
    timestamp: str | None = None

    model_config = {"populate_by_name": True}


class DiscoverResponse(BaseModel):
    request_id: str
    transaction_id: str
    patient: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class LinkInitRequest(BaseModel):
    request_id: str = Field(..., alias="requestId")
    transaction_id: str = Field(..., alias="transactionId")
    patient: dict[str, Any]
    timestamp: str | None = None

    model_config = {"populate_by_name": True}


class LinkInitResponse(BaseModel):
    request_id: str
    transaction_id: str
    link: dict[str, Any] = Field(default_factory=dict)
    error: dict[str, Any] | None = None


class LinkConfirmRequest(BaseModel):
    request_id: str = Field(..., alias="requestId")
    transaction_id: str = Field(..., alias="transactionId")
    confirmation: dict[str, Any]
    timestamp: str | None = None

    model_config = {"populate_by_name": True}


class LinkConfirmResponse(BaseModel):
    request_id: str
    transaction_id: str
    patient: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class DataRequest(BaseModel):
    request_id: str = Field(..., alias="requestId")
    transaction_id: str = Field(..., alias="transactionId")
    consent_id: str
    care_contexts: list[dict[str, Any]] = Field(default_factory=list)
    date_range: dict[str, Any] = Field(default_factory=dict)
    data_push_url: str = ""
    key_material: dict[str, Any] = Field(default_factory=dict)
    timestamp: str | None = None

    model_config = {"populate_by_name": True}


class HIPService:
    """Health Information Provider (HIP) orchestrator for ABDM M2 certification."""

    def __init__(self, client: ABDMClient | None = None) -> None:
        self._client = client or ABDMClient()

    # ------------------------------------------------------------------
    # 1. Care Context Discovery
    # ------------------------------------------------------------------

    async def on_discover(self, db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        return await m2_linking.discover(self._client, db, payload)

    async def on_link_init(self, db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        return await m2_linking.challenge(self._client, db, payload, confirm=False)

    async def on_link_confirm(self, db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        return await m2_linking.challenge(self._client, db, payload, confirm=True)

    async def hip_add_care_contexts(
        self,
        *,
        patient_id: str,
        abha_address: str,
        care_contexts: list[dict[str, str]],
        link_access_token: str | None = None,
        user_id: str | None = None,
        hi_type: str = "OPConsultation",
    ) -> dict[str, Any]:
        """Push newly created OPD/IPD care contexts from HIP to patient's ABHA locker."""
        references = {context.get("referenceNumber", "") for context in care_contexts}
        if not 1 <= len(care_contexts) <= 20 or len(references) != len(care_contexts) or any(
            not ref.strip() or len(ref) > 100 for ref in references
        ):
            raise ABDMError("Provide 1 to 20 distinct care context references", "ABDM-1027", 422)
        hospital = current_hospital.get()
        if hospital is None:
            raise ABDMError("Hospital context is required to link care contexts", http_status=403)

        settings = self._client._request_adapter().settings
        mode = settings.abdm_env
        configured_hip = hospital.get("hip_id")
        if mode != ABDMMode.MOCK and not configured_hip:
            raise ABDMError("HIP linking requires a configured HIP ID", http_status=503)
        if mode != ABDMMode.MOCK and not (link_access_token or "").strip():
            raise ABDMError("A patient link token is required", http_status=403)
        hip_id = str(configured_hip or settings.hip_id)

        if mode == ABDMMode.MOCK:
            raise ABDMError("Simulations cannot link clinical records", http_status=403)
        req_id = str(uuid.uuid4())
        payload = {
            "requestId": req_id, "abhaAddress": abha_address,
            "patient": [{"referenceNumber": patient_id, "display": "Hospital patient",
                         "careContexts": care_contexts, "hiType": hi_type, "count": len(care_contexts)}],
        }
        headers = {"X-HIP-ID": hip_id, "X-LINK-TOKEN": str(link_access_token)}
        await stage_link_request(
            hospital_id=hospital["hospital_id"], patient_id=patient_id, abha_address=abha_address,
            request_id=req_id, hip_id=hip_id, mode=mode.value, care_contexts=care_contexts,
        )

        try:
            res = await self._client._make_request(
                method="POST", endpoint=ABDM_ENDPOINTS["hip_link_add_contexts"],
                data=payload, headers=headers, user_id=user_id,
            )
            if res.get("error") or res.get("status") in ("FAILED", "FAILURE"):
                await finish_link_request(req_id, hip_id, mode.value, succeeded=False)
                raise ABDMError("Gateway refused care context", http_status=502)
        except ABDMError as exc:
            # A timeout or transport error can occur after the gateway accepted the request.
            if exc.http_status and 400 <= exc.http_status < 500 and exc.http_status not in (408, 429):
                await finish_link_request(req_id, hip_id, mode.value, succeeded=False)
            raise

        return {"request_id": req_id, "status": "LINK_REQUESTED", "gateway_response": res}

    async def generate_link_token(self, *, patient_id: str, abha_address: str,
                                  demographics: dict, user_id: str | None = None) -> dict[str, Any]:
        """Bind token issuance to the verified hospital record before dispatch."""
        from app.core.redis_state import InMemoryRedisFallback, get_redis
        redis_client = await get_redis()
        if isinstance(redis_client, InMemoryRedisFallback):
            raise ABDMError("Shared token storage required", http_status=503)
        params = m2_linking.scope()
        if self._client.mode.value != params["mode"]:
            raise _consent_denied()
        pending = {"patient": patient_id, "address": abha_address, **params}
        cached = await redis_client.get(tenant_cache_key(f"abdm:hip:link-token:{patient_id}"))
        if cached:
            record = json.loads(decrypt_field(cached))
            if record.get("token") and all(record.get(k) == v for k, v in pending.items()):
                return {"status": "TOKEN_AVAILABLE"}
        limit_key = tenant_cache_key(f"abdm:hip:token-limit:{patient_id}")
        attempts = await redis_client.incr(limit_key)
        if attempts == 1:
            await redis_client.expire(limit_key, 86400)
        if attempts > 3:
            raise ABDMError("HIP link-token request limit exceeded (3 per 24 hours)", "ABDM-1027", 429)
        request_id = str(uuid.uuid4())
        key = tenant_cache_key(f"abdm:hip:link-token-request:{request_id}")
        await redis_client.set(key, encrypt_field(json.dumps(pending)), ex=1800)
        result = await self._client._make_request(
            method="POST", endpoint=ABDM_ENDPOINTS["hip_generate_link_token"],
            headers={"X-HIP-ID": params["hip"]},
            data={**demographics, "requestId": request_id, "abhaAddress": abha_address}, user_id=user_id,
        )
        if result.get("error") or result.get("status") in ("FAILED", "FAILURE"):
            await redis_client.delete(key)
            raise ABDMError("Gateway refused token request", http_status=502)
        return {"request_id": request_id, "status": "TOKEN_REQUESTED"}

    # ------------------------------------------------------------------
    # 4. Consent Notification Webhook (`/v0.5/consents/hip/notify`)
    # ------------------------------------------------------------------

    async def on_consent_notify(
        self,
        db: AsyncSession,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        req_id = payload.get("requestId") or str(uuid.uuid4())
        notification = payload.get("notification") or {}
        if not isinstance(notification, dict):
            raise ABDMError("Invalid HIP notification", http_status=422)
        detail = notification.get("consentDetail") or {}
        if not isinstance(detail, dict) or any(
            not isinstance(detail.get(field, {}), dict) for field in ("hip", "hiu", "patient", "permission", "purpose")
        ):
            raise ABDMError("Invalid consent detail", http_status=422)
        mock = self._client.mode == ABDMMode.MOCK
        hospital = current_hospital.get()
        if not mock and (not hospital or not hospital.get("hip_id")):
            raise _consent_denied()
        hip_id = str(hospital["hip_id"]) if hospital and hospital.get("hip_id") else self._client.settings.hip_id
        consent_id = notification.get("consentId") or detail.get("consentId") or (str(uuid.uuid4()) if mock else "")
        consent_status = str(notification.get("status", "GRANTED" if mock else "")).upper()
        signature = notification.get("signature")
        is_verified = False
        if not mock:
            if consent_status not in {"GRANTED", "REVOKED", "EXPIRED"}:
                raise ABDMError("Unsupported HIP notification", "ABDM-CONSENT-NOTIFY", 422)
            if consent_status == "GRANTED":
                if not isinstance(signature, str) or not signature.strip():
                    raise ABDMError("Signed consent grant required", "ABDM-SIG-INVALID", 401)
                if (detail.get("consentId") != notification.get("consentId")
                        or (detail.get("hip") or {}).get("id") != hip_id or not (detail.get("hiu") or {}).get("id")):
                    raise _consent_denied()
                trust = callback_trust.trusted_profile(self._client.mode)
                if not trust:
                    raise ABDMError("Consent trust unavailable", "ABDM-TRUST", 503)
                if not trust.verify_grant(detail, signature):
                    raise ABDMError("Invalid consent grant", "ABDM-SIG-INVALID", 401)
                is_verified = True

        notified_hip = (detail.get("hip") or {}).get("id")
        if not mock and notified_hip and notified_hip != hip_id:
            raise _consent_denied()
        if not isinstance(consent_id, str) or not consent_id.strip() or consent_status not in {"REQUESTED", "GRANTED", "DENIED", "REVOKED", "EXPIRED"}:
            raise ABDMError("Consent notification requires an ID and status", "ABDM-CONSENT-NOTIFY", 422)

        from app.models.abdm import ABDMConsentArtefact

        query = select(ABDMConsentArtefact).where(
            ABDMConsentArtefact.consent_id == consent_id, ABDMConsentArtefact.is_deleted.is_(False),
        )
        if hospital:
            query = query.where(ABDMConsentArtefact.hospital_id == hospital["hospital_id"])
        existing = await db.scalar(query.with_for_update())
        if existing and (existing.role != "HIP" or existing.hip_id != hip_id):
            raise _consent_denied()
        terminal_statuses = {"REVOKED", "EXPIRED", "DENIED"}
        if existing and existing.status in terminal_statuses and consent_status not in terminal_statuses:
            raise _consent_denied()
        if not mock and not existing and consent_status != "GRANTED":
            raise ABDMError("HIP consent artefact not found", "ABDM-CONSENT-NOTIFY", 404)

        if not mock and existing and consent_status == "GRANTED" and existing.artefact_payload != detail:
            raise _consent_denied()
        if consent_status == "GRANTED" or not existing:
            perm = detail.get("permission") or {}
            date_range = perm.get("dateRange") or {}
            if not isinstance(date_range, dict):
                raise ABDMError("Invalid consent date range", http_status=422)
            now = datetime.now(UTC)
            patient_abha = (detail.get("patient") or {}).get("id")
            hi_types = detail.get("hiTypes") or []
            care_contexts = detail.get("careContexts") or []
            if mock:
                date_from = self._parse_iso(date_range.get("from"), now - timedelta(days=365))
                date_to = self._parse_iso(date_range.get("to"), now)
                erase_at = self._parse_iso(perm.get("dataEraseAt"), now + timedelta(days=30))
                patient_abha = patient_abha or "unknown@sbx"
            else:
                try:
                    date_from = _consent_timestamp(date_range.get("from"))
                    date_to = _consent_timestamp(date_range.get("to"))
                    erase_at = _consent_timestamp(perm.get("dataEraseAt"))
                except ValueError as exc:
                    raise ABDMError("Consent notification requires valid timestamps", "ABDM-CONSENT-NOTIFY", 422) from exc
                if date_from > date_to or erase_at <= now or not _has_consent_scope(patient_abha, care_contexts, hi_types):
                    raise ABDMError("Consent notification requires a valid patient and record scope", "ABDM-CONSENT-NOTIFY", 422)

            if existing is None:
                existing = ABDMConsentArtefact(consent_id=consent_id, role="HIP", hip_id=hip_id)
                db.add(existing)
            existing.patient_abha = patient_abha
            existing.hiu_id = (detail.get("hiu") or {}).get("id")
            existing.hi_types = hi_types
            existing.care_contexts = care_contexts
            existing.date_from = date_from
            existing.date_to = date_to
            existing.data_erase_at = erase_at
            existing.purpose_code = (detail.get("purpose") or {}).get("code", "CAREMGT")
            existing.purpose_text = (detail.get("purpose") or {}).get("text", "Care Management")
            existing.artefact_payload = detail

        existing.status = consent_status
        existing.signature_verified = is_verified
        if consent_status == "GRANTED":
            existing.signature = signature or None
        # Acknowledge the callback only once the tenant-scoped change is durable.
        await db.commit()

        await self._client.record_transaction(
            request_id=req_id,
            correlation_id=consent_id,
            direction="INBOUND",
            http_method="POST",
            endpoint="/api/v1/abdm/v0.5/consents/hip/notify",
            http_status=202,
            payload=payload,
        )

        return await self.acknowledge_consent(payload, hip_id)

    async def acknowledge_consent(self, payload: dict[str, Any], hip_id: str) -> dict[str, Any]:
        notification = payload["notification"]
        consent_id = notification.get("consentId") or notification["consentDetail"]["consentId"]
        req_id = payload["requestId"]
        on_notify_body = {
            "requestId": str(uuid.uuid4()),
            "timestamp": utc_timestamp_iso(),
            "acknowledgement": {"status": "OK", "consentId": consent_id},
            "response": {"requestId": req_id},
        }
        await self._client._make_request(
            method="POST",
            endpoint=ABDM_ENDPOINTS["hip_consent_on_notify"],
            data=on_notify_body,
            headers={"X-HIP-ID": hip_id},
            correlation_id=consent_id,
        )
        return on_notify_body

    # ------------------------------------------------------------------
    # 5. Health Information Request & Fidelius-Encrypted FHIR R4 Push
    # ------------------------------------------------------------------

    async def on_data_request(
        self, db: AsyncSession, payload: dict[str, Any]
    ) -> dict[str, Any]:
        req_id = payload.get("requestId") or str(uuid.uuid4())
        txn_id = payload.get("transactionId") or str(uuid.uuid4())
        hi_req = payload.get("hiRequest") or {}
        if not isinstance(hi_req, dict) or not isinstance(hi_req.get("consent", {}), dict):
            raise ABDMError("Invalid transfer request", http_status=422)
        consent_id = hi_req.get("consent", {}).get("id") or payload.get("consent_id") or ""
        data_push_url = hi_req.get("dataPushUrl") or payload.get("data_push_url") or ""
        key_material = hi_req.get("keyMaterial") or payload.get("key_material") or {}
        mock = self._client.mode == ABDMMode.MOCK
        if not mock and (not isinstance(consent_id, str) or not consent_id.strip()
                         or not isinstance(data_push_url, str)):
            raise ABDMError("Invalid transfer identifiers", http_status=422)
        hospital = current_hospital.get()
        if not mock and (not hospital or not hospital.get("hip_id")):
            raise _consent_denied()
        hip_id = str(hospital["hip_id"]) if hospital and hospital.get("hip_id") else self._client.settings.hip_id
        has_recipient_keys = bool(isinstance(key_material, dict) and isinstance(key_material.get("dhPublicKey"), dict)
                                  and key_material["dhPublicKey"].get("keyValue") and key_material.get("nonce"))

        await self._client.record_transaction(
            request_id=req_id,
            correlation_id=txn_id,
            direction="INBOUND",
            http_method="POST",
            endpoint="/api/v1/abdm/v0.5/health-information/hip/request",
            http_status=202,
            payload=payload,
        )

        artefact = await self._load_consent_artefact(db, consent_id)
        if artefact and artefact.get("status") != "GRANTED":
            raise _consent_denied()
        if not mock and artefact and not isinstance(hi_req.get("dateRange"), dict):
            raise ABDMError("A requested date range is required", http_status=422)
        scope = self._verified_transfer_scope(artefact, hospital, hi_req.get("dateRange")) if not mock else None

        from app.services.ipd_abdm import discharge_bundle, ipd_references

        inpatient = {}
        recorded_contexts = (artefact or {}).get("care_contexts") or []
        recorded_types = (artefact or {}).get("hi_types") or []
        if not mock and (not has_recipient_keys or not data_push_url):
            raise ABDMError("Live export requires recipient key material and a delivery URL", "ABDM-FHIR-RECIPIENT", 422)
        if not mock and not callback_trust.trusted_recipient(
            self._client.mode, (artefact or {}).get("hiu_id") or "", data_push_url
        ):
            raise _consent_denied()
        references = ipd_references(recorded_contexts)
        if references and len(recorded_contexts) != 1:
            raise ABDMError("Request one inpatient discharge document per transfer", "ABDM-IPD-422", 422)
        for reference in references:
            if not has_recipient_keys:
                raise ABDMError("Discharge export requires recipient key material", "ABDM-IPD-422", 422)
            window = (scope.date_from, scope.date_to) if scope else None
            inpatient[reference] = await discharge_bundle(db, reference, consent_id, requested_window=window)

        # Validate every requested record before acknowledging or pushing any data.
        care_contexts = recorded_contexts or [
            {"careContextReference": f"ENC-{txn_id[:8]}"}
        ]
        hi_types = recorded_types or [
            "OPConsultation",
            "Prescription",
            "DiagnosticReport",
        ]

        pages: list[dict[str, Any]] = []
        manifest: list[dict[str, Any]] = []
        providers: set[str] = set()
        recipient_expiry = None
        if not mock:
            refs = [_care_context_reference(entry) for entry in care_contexts]
            if len(set(refs)) != len(refs) or (references and set(hi_types) != {"DischargeSummary"}):
                raise _consent_denied()
        if not has_recipient_keys:
            key_material = generate_ephemeral_keypair().to_key_material()
        status_entries: list[dict[str, Any]] = []

        for ctx in care_contexts:
            ref = _care_context_reference(ctx)
            if ref is None:
                if not mock:
                    raise ABDMError("Live export requires a care context reference", "ABDM-FHIR-CONSENT", 422)
                ref = "ENC-DEFAULT"
            if ref.startswith("IPD-"):
                bundles = [inpatient[ref]]
            else:
                bundles = await self._build_fhir_bundles_for_context(db, ref, hi_types, scope=scope)

            for bundle in bundles:
                providers.update(str(e["resource"]["id"]) for e in bundle["entry"]
                                 if e["resource"]["resourceType"] == "Practitioner")
                if not mock and recipient_expiry is None:
                    recipient_expiry = m2_delivery.validate_keys(key_material)
                manifest.append({"context": ref, "resources": [
                    (item["resource"]["resourceType"], item["resource"]["id"])
                    for item in bundle["entry"][1:]
                ]})
                pages.append(m2_delivery.page(bundle, ref, key_material))
            status_entries.append(
                {
                    "careContextReference": ref,
                    "hiStatus": "OK",
                    "description": "Delivered via Fidelius ECDH+AES-256-GCM",
                }
            )

        on_req_body = {
            "requestId": str(uuid.uuid4()),
            "timestamp": utc_timestamp_iso(),
            "hiRequest": {"transactionId": txn_id, "sessionStatus": "ACKNOWLEDGED"},
            "response": {"requestId": req_id},
        }
        if not pages:
            raise _consent_denied()
        if not mock:
            await m4_evidence.require_exchange(db, "HIP", providers)
        fingerprint = {"request": hi_req, "records": manifest, "consent": consent_id, "hip": hip_id,
                       "recipient": data_push_url, "keys": key_material}

        async def deliver(step: str, endpoint: str, data: dict, recipient: bool = False) -> None:
            async def send() -> None:
                now = datetime.now(UTC)
                if scope and (scope.data_erase_at <= now or recipient_expiry is None or recipient_expiry <= now):
                    raise _consent_denied()
                options = ({"target": "recipient", "require_auth": False} if recipient
                           else {"headers": {"X-HIP-ID": hip_id}})
                response = await self._client._make_request(
                    method="POST", endpoint=endpoint, data=data, correlation_id=txn_id, **options,
                )
                if isinstance(response, dict) and (response.get("error") or response.get("status") in ("FAILED", "FAILURE")):
                    raise ABDMError("Transfer refused", http_status=502)
            if mock:
                await send()
            else:
                await m2_delivery.checkpoint(txn_id, step, fingerprint, send)

        await deliver("ack", ABDM_ENDPOINTS["hip_hi_on_request"], on_req_body)
        if data_push_url:
            for index, page in enumerate(pages):
                await deliver(f"page_{index}", data_push_url, {
                    "pageNumber": index, "pageCount": len(pages), "transactionId": txn_id, **page,
                }, recipient=True)

        # Send delivery confirmation to the gateway.
        notify_payload = {
            "requestId": str(uuid.uuid4()),
            "timestamp": utc_timestamp_iso(),
            "notification": {
                "consentId": consent_id,
                "transactionId": txn_id,
                "doneAt": utc_timestamp_iso(),
                "notifier": {"type": "HIP", "id": hip_id},
                "statusNotification": {
                    "sessionStatus": "TRANSFERRED",
                    "hipId": hip_id,
                    "statusResponses": status_entries,
                },
            },
        }
        await deliver("notify", ABDM_ENDPOINTS["hi_notify"], notify_payload)

        return {
            "transaction_id": txn_id,
            "consent_id": consent_id,
            "bundles_pushed": len(pages),
            "encryption": "FIDELIUS_ECDH_CURVE25519_AES256_GCM",
            "session_status": "TRANSFERRED",
        }

    # ------------------------------------------------------------------
    # Internal DB & FHIR Serialization Helpers
    # ------------------------------------------------------------------

    async def _load_consent_artefact(
        self, db: AsyncSession, consent_id: str
    ) -> dict[str, Any] | None:
        from app.models.abdm import ABDMConsentArtefact

        query = select(ABDMConsentArtefact).where(
            ABDMConsentArtefact.consent_id == consent_id, ABDMConsentArtefact.is_deleted.is_(False),
        )
        hospital = current_hospital.get()
        if hospital:
            query = query.where(ABDMConsentArtefact.hospital_id == hospital["hospital_id"])
        # Keep a concurrent revocation from changing this artefact during the transfer.
        row = await db.scalar(query.with_for_update(read=True))
        if row is None:
            return None
        if self._client.mode != ABDMMode.MOCK and row.status == "GRANTED":
            trust = callback_trust.trusted_profile(self._client.mode)
            detail = row.artefact_payload
            if (not trust or not isinstance(detail, dict) or not row.signature
                    or not trust.verify_grant(detail, row.signature)
                    or detail.get("consentId") != consent_id
                    or (detail.get("hiu") or {}).get("id") != row.hiu_id
                    or (detail.get("hip") or {}).get("id") != row.hip_id
                    or (detail.get("patient") or {}).get("id") != row.patient_abha
                    or detail.get("careContexts") != row.care_contexts or detail.get("hiTypes") != row.hi_types):
                raise _consent_denied()
            permission = detail["permission"]
            if (_consent_timestamp(permission["dataEraseAt"]) != row.data_erase_at
                    or _consent_timestamp(permission["dateRange"]["from"]) != row.date_from
                    or _consent_timestamp(permission["dateRange"]["to"]) != row.date_to):
                raise _consent_denied()
        return {
            "hiu_id": row.hiu_id,
            "status": row.status, "role": row.role, "hospital_id": str(row.hospital_id), "hip_id": row.hip_id,
            "signature_verified": row.signature_verified, "patient_abha": row.patient_abha,
            "hi_types": row.hi_types, "care_contexts": row.care_contexts,
            "date_from": row.date_from, "date_to": row.date_to, "data_erase_at": row.data_erase_at,
        }

    @staticmethod
    def _verified_transfer_scope(
        artefact: dict[str, Any] | None, hospital: dict[str, Any] | None, requested_window: Any,
    ) -> HIPRecordScope:
        if (
            not artefact or not hospital or artefact.get("role") != "HIP" or not artefact.get("signature_verified")
            or artefact.get("hospital_id") != str(hospital["hospital_id"]) or artefact.get("hip_id") != hospital["hip_id"]
            or not _has_consent_scope(artefact.get("patient_abha"), artefact.get("care_contexts"), artefact.get("hi_types"))
        ):
            raise _consent_denied()
        try:
            date_from = _consent_timestamp(artefact.get("date_from"))
            date_to = _consent_timestamp(artefact.get("date_to"))
            erase_at = _consent_timestamp(artefact.get("data_erase_at"))
            if requested_window is not None:
                if not isinstance(requested_window, dict):
                    raise ValueError("Invalid requested date range")
                start = _consent_timestamp(requested_window.get("from"))
                end = _consent_timestamp(requested_window.get("to"))
            else:
                start, end = date_from, date_to
        except ValueError as exc:
            raise _consent_denied() from exc
        if erase_at <= datetime.now(UTC) or not date_from <= start <= end <= date_to:
            raise _consent_denied()
        references = [item.get("patientReference") for item in artefact["care_contexts"] if "patientReference" in item]
        if references and (len(references) != len(artefact["care_contexts"])
                           or any(not isinstance(ref, str) or not ref.strip() or ref != references[0]
                                  for ref in references)):
            raise _consent_denied()
        return HIPRecordScope(str(hospital["hospital_id"]), artefact["patient_abha"], start, end, erase_at,
                              references[0] if references else None)

    async def _build_fhir_bundles_for_context(
        self,
        db: AsyncSession,
        care_context_ref: str,
        hi_types: list[str],
        *,
        scope: HIPRecordScope | None = None,
    ) -> list[dict[str, Any]]:
        """Use recorded clinical data for live exchanges and keep fixtures in MOCK."""
        mock = self._client.mode == ABDMMode.MOCK
        supported = {"OPConsultation", "Prescription"}
        requested = set(hi_types) & supported
        if not mock and (not requested or set(hi_types) - supported):
            raise ABDMError("Unsupported encounter document type", "ABDM-FHIR-TYPE", 422)

        bundles = []
        if requested:
            try:
                bundles = await self._stored_fhir_bundles(db, care_context_ref, requested, scope)
            except ABDMError as exc:
                if not mock or exc.error_code not in {"ABDM-FHIR-NOT-FOUND", "ABDM-FHIR-IDENTIFIER"}:
                    raise
                return self._mock_fhir_bundles(care_context_ref, hi_types)
        if mock:
            bundles.extend(self._mock_fhir_bundles(care_context_ref, list(set(hi_types) - supported)))
        return bundles

    async def _stored_fhir_bundles(
        self, db: AsyncSession, care_context_ref: str, requested: set[str], scope: HIPRecordScope | None,
    ) -> list[dict[str, Any]]:
        from sqlalchemy.orm import load_only, selectinload

        from app.models.abdm import ABDMCareContextLink
        from app.models.clinical import ClinicalNote, Prescription, PrescriptionStatus
        from app.models.encounter import Encounter
        from app.models.patient import Patient
        from app.models.tenant import Hospital
        from app.models.user import User

        missing_record = ABDMError("Required encounter records are unavailable", "ABDM-FHIR-NOT-FOUND", 404)
        try:
            encounter_id = str(uuid.UUID(care_context_ref))
        except ValueError as exc:
            raise missing_record from exc
        encounter_query = select(Encounter).where(Encounter.id == encounter_id, Encounter.is_deleted.is_(False))
        tenant = current_hospital.get()
        if tenant:
            encounter_query = encounter_query.where(Encounter.hospital_id == tenant["hospital_id"])
        encounter = await db.scalar(encounter_query)
        if encounter is None:
            if scope:
                raise _consent_denied()
            raise missing_record
        hid = encounter.hospital_id
        patient = await db.scalar(select(Patient).options(load_only(
            Patient.id, Patient.first_name, Patient.last_name, Patient.gender, Patient.date_of_birth,
            Patient.abha_id, Patient.abha_address, Patient.registration_number, Patient.abha_kyc_status, Patient.abha_verified_at,
        )).where(Patient.id == encounter.patient_id, Patient.hospital_id == hid, Patient.is_deleted.is_(False)))
        hospital = await db.scalar(select(Hospital).where(
            Hospital.id == hid, Hospital.is_deleted.is_(False), Hospital.is_active.is_(True),
        ))
        if patient is None or hospital is None:
            raise missing_record
        visit_start = encounter.start_time or encounter.check_in_time or encounter.created_at
        if scope:
            if (patient.abha_kyc_status != "VERIFIED" or not patient.abha_verified_at
                    or (scope.patient_reference and scope.patient_reference != str(patient.id))):
                raise _consent_denied()
            if str(hid) != scope.hospital_id or patient.abha_address != scope.patient_abha or not (
                scope.date_from <= visit_start <= scope.date_to
            ):
                raise _consent_denied()
            linked = await db.scalar(select(ABDMCareContextLink.id).where(
                ABDMCareContextLink.hospital_id == hid, ABDMCareContextLink.patient_id == patient.id,
                ABDMCareContextLink.abha_address == scope.patient_abha,
                ABDMCareContextLink.care_context_ref == care_context_ref,
                ABDMCareContextLink.link_request_mode == self._client.mode.value,
                ABDMCareContextLink.link_request_hip_id == (tenant or {}).get("hip_id"),
                ABDMCareContextLink.status == "LINKED", ABDMCareContextLink.is_deleted.is_(False),
            ).limit(1))
            if linked is None:
                raise _consent_denied()

        rx_query = select(Prescription).options(
            load_only(Prescription.id, Prescription.doctor_id, Prescription.created_at, Prescription.signed_at),
            selectinload(Prescription.items),
        ).where(
            Prescription.hospital_id == hid, Prescription.encounter_id == encounter.id,
            Prescription.is_deleted.is_(False), Prescription.signed_at.is_not(None), Prescription.status.in_([
                PrescriptionStatus.SIGNED, PrescriptionStatus.PARTIALLY_DISPENSED, PrescriptionStatus.DISPENSED,
            ]),
        )
        if scope:
            rx_time = func.coalesce(Prescription.signed_at, Prescription.created_at)
            rx_query = rx_query.where(rx_time.between(scope.date_from, scope.date_to))
        prescriptions = (await db.scalars(rx_query.order_by(Prescription.signed_at, Prescription.id))).all()
        orders = [
            (rx, sorted((item for item in rx.items if not item.is_deleted and item.hospital_id == hid),
                        key=lambda item: str(item.id)))
            for rx in prescriptions
        ]
        orders = [(rx, items) for rx, items in orders if items]
        if "Prescription" in requested and not orders:
            raise missing_record

        doctor_ids = {encounter.doctor_id} | {rx.doctor_id for rx, _ in orders}
        doctors_query = select(User).options(load_only(
            User.id, User.full_name, User.registration_number,
        )).where(User.hospital_id == hid, User.id.in_(doctor_ids), User.is_deleted.is_(False)).order_by(User.id)
        doctors = (await db.scalars(doctors_query)).all()
        if {str(doctor.id) for doctor in doctors} != {str(doctor_id) for doctor_id in doctor_ids}:
            raise missing_record
        if requested and not (
            (patient.registration_number or "").strip()
            and (hospital.hfr_facility_id or "").strip()
            and all((doctor.registration_number or "").strip() for doctor in doctors)
        ):
            raise ABDMError(
                "Prescription export requires a patient UHID, practitioner registration numbers and an HFR facility ID",
                "ABDM-FHIR-IDENTIFIER", 422,
            )
        practitioners = {
            str(doctor.id): build_practitioner_resource(str(doctor.id), doctor.full_name, doctor.registration_number)
            for doctor in doctors
        }

        patient_res = build_patient_resource(
            str(patient.id), f"{patient.first_name} {patient.last_name}", patient.gender.value,
            patient.date_of_birth.isoformat() if patient.date_of_birth else None, abha_id=patient.abha_id,
            uhid=patient.registration_number, hospital_id=str(hid),
        )
        organization = build_organization_resource(str(hid), hospital.name, hospital.hfr_facility_id)
        if not hospital.hfr_facility_id:
            organization.pop("identifier", None)
        attending = practitioners[str(encounter.doctor_id)]
        encounter_res = build_encounter_resource(
            str(encounter.id), str(patient.id), str(encounter.doctor_id),
            encounter.status.value, encounter.encounter_type.value,
            visit_start.isoformat(),
            encounter.end_time.isoformat() if encounter.end_time else None,
        )
        if encounter.end_time is None:
            encounter_res["period"].pop("end", None)

        bundles = []
        medications = []
        for rx, items in orders:
            authored_on = (rx.signed_at or rx.created_at).isoformat()
            requests = [build_medication_request(
                str(item.id), str(patient.id), str(rx.doctor_id), str(encounter.id),
                item.drug_name, item.dosage, item.frequency, item.duration_days,
                snomed_ct_code=item.snomed_ct_code, authored_on=authored_on, quantity=item.quantity,
                route=item.route, substitutable=item.is_substitutable,
                additional_instructions=[*(item.meal_timing or []), *([item.instructions] if item.instructions else [])],
            ) for item in items]
            medications.extend(requests)
            if "Prescription" in requested:
                bundles.append(build_prescription_bundle(
                    patient=patient_res, practitioner=practitioners[str(rx.doctor_id)],
                    organization=organization, encounter=encounter_res, medications=requests,
                    encounter_practitioner=attending, authored_on=authored_on,
                ))

        if "OPConsultation" in requested:
            notes_query = select(ClinicalNote).where(
                ClinicalNote.hospital_id == hid, ClinicalNote.encounter_id == encounter.id,
                ClinicalNote.is_deleted.is_(False), ClinicalNote.finalized_at.is_not(None),
                ClinicalNote.author_id == encounter.doctor_id, ClinicalNote.note_type == "SOAP",
            ).order_by(ClinicalNote.finalized_at.desc(), ClinicalNote.id).limit(1)
            if scope:
                notes_query = notes_query.where(ClinicalNote.finalized_at.between(scope.date_from, scope.date_to))
            note = await db.scalar(notes_query)
            if not note or not note.finalized_at or not note.assessment or not note.icd_codes:
                raise missing_record
            conditions = [
                build_condition_resource(str(uuid.uuid5(uuid.UUID(str(note.id)), code)), str(patient.id),
                                         str(encounter.id), code, note.assessment)
                for code in dict.fromkeys(note.icd_codes)
            ]
            for condition in conditions:
                condition["recordedDate"] = note.finalized_at.isoformat()
            observations = []
            for field, loinc, label, unit in (
                ("temperature", "8310-5", "Body temperature", "Cel"), ("pulse", "8867-4", "Heart rate", "/min"),
                ("bp_systolic", "8480-6", "Systolic blood pressure", "mm[Hg]"),
                ("bp_diastolic", "8462-4", "Diastolic blood pressure", "mm[Hg]"),
                ("spo2", "59408-5", "Oxygen saturation by pulse oximetry", "%"),
                ("respiratory_rate", "9279-1", "Respiratory rate", "/min"),
                ("height", "8302-2", "Body height", "cm"), ("weight", "29463-7", "Body weight", "kg"),
                ("bmi", "39156-5", "Body mass index", "kg/m2"),
            ):
                value = (note.vitals or {}).get(field)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    obs = build_observation_resource(str(uuid.uuid5(uuid.UUID(str(note.id)), field)),
                                                     str(patient.id), str(encounter.id), loinc, label, value, unit)
                    obs["effectiveDateTime"] = note.created_at.isoformat()
                    observations.append(obs)
            bundles.insert(0, build_op_consult_bundle(
                patient=patient_res, practitioner=attending, organization=organization,
                encounter=encounter_res, conditions=conditions, medications=medications, observations=observations,
                authored_on=note.finalized_at.isoformat(),
                soap=[("Subjective", note.subjective), ("Objective", note.objective),
                      ("Assessment", note.assessment), ("Plan", note.plan)],
                additional_practitioners=[resource for resource in practitioners.values() if resource is not attending],
            ))
        return bundles

    def _mock_fhir_bundles(self, care_context_ref: str, hi_types: list[str]) -> list[dict[str, Any]]:
        """Produce example documents for a simulated care context."""
        if not hi_types:
            return []
        patient_res = build_patient_resource(
            patient_id=f"pat-{care_context_ref[:8]}",
            name="Verified ABHA Patient",
            gender="OTHER",
            dob="1990-01-01",
            uhid=f"MOCK-{care_context_ref[:8]}",
            hospital_id="mock",
        )
        practitioner_res = build_practitioner_resource(
            practitioner_id="prac-hms-01",
            name="Dr. Rajesh Sharma, MD",
            registration_number="NMC-2018-94021",
        )
        org_res = build_organization_resource(
            org_id=self._client.settings.hip_id,
            name="HMS Platform NABH Accredited Hospital",
            hfr_id=self._client.settings.hfr_facility_id or self._client.settings.hip_id,
        )
        encounter_res = build_encounter_resource(
            encounter_id=care_context_ref,
            patient_id=patient_res["id"],
            doctor_id=practitioner_res["id"],
            status="COMPLETED",
            encounter_type="OPD",
            start_time=utc_timestamp_iso(),
        )
        conditions: list[dict[str, Any]] = []
        observations: list[dict[str, Any]] = []
        medications: list[dict[str, Any]] = []

        if "OPConsultation" in hi_types or "DischargeSummary" in hi_types:
            conditions.append(
                build_condition_resource(
                    condition_id=str(uuid.uuid4()),
                    patient_id=patient_res["id"],
                    encounter_id=encounter_res["id"],
                    icd_code="J02.9",
                    display_name="Acute pharyngitis, unspecified",
                )
            )
        if "OPConsultation" in hi_types or "DiagnosticReport" in hi_types:
            observations.append(
                build_observation_resource(
                    observation_id=str(uuid.uuid4()),
                    patient_id=patient_res["id"],
                    encounter_id=encounter_res["id"],
                    code="8867-4",
                    display="Heart rate",
                    value=76.0,
                    unit="beats/minute",
                )
            )
        if "Prescription" in hi_types or "OPConsultation" in hi_types or "DischargeSummary" in hi_types:
            medications.append(
                build_medication_request(
                    med_id=str(uuid.uuid4()),
                    patient_id=patient_res["id"],
                    doctor_id=practitioner_res["id"],
                    encounter_id=encounter_res["id"],
                    medication_name="Paracetamol 650mg Tablet",
                    dosage="1 Tablet",
                    frequency="TDS",
                    duration_days=3,
                )
            )

        bundles: list[dict[str, Any]] = []
        if "OPConsultation" in hi_types:
            bundles.append(
                build_op_consult_bundle(
                    patient=patient_res,
                    practitioner=practitioner_res,
                    organization=org_res,
                    encounter=encounter_res,
                    conditions=conditions,
                    observations=observations,
                    medications=medications,
                )
            )
        if "Prescription" in hi_types and medications:
            bundles.append(
                build_prescription_bundle(
                    patient=patient_res,
                    practitioner=practitioner_res,
                    organization=org_res,
                    encounter=encounter_res,
                    medications=medications,
                )
            )
        if "DiagnosticReport" in hi_types:
            diag = build_diagnostic_report_resource(
                report_id=str(uuid.uuid4()),
                patient_id=patient_res["id"],
                encounter_id=encounter_res["id"],
                title="Complete Blood Count & Glycemic Panel",
                conclusion="Mild leukocytosis; HbA1c elevated at 7.8%. Clinical correlation advised.",
                observation_ids=[o["id"] for o in observations],
            )
            bundles.append(
                build_diagnostic_report_bundle(
                    patient=patient_res,
                    practitioner=practitioner_res,
                    organization=org_res,
                    encounter=encounter_res,
                    report=diag,
                    observations=observations,
                )
            )
        if "DischargeSummary" in hi_types:
            bundles.append(
                build_discharge_summary_bundle(
                    patient=patient_res,
                    practitioner=practitioner_res,
                    organization=org_res,
                    encounter=encounter_res,
                    conditions=conditions,
                    medications=medications,
                )
            )
        return bundles

    @staticmethod
    def _parse_iso(val: str | None, fallback: datetime) -> datetime:
        if not val:
            return fallback
        try:
            return datetime.fromisoformat(val)
        except Exception:
            logging.getLogger(__name__).exception("Operation failed at an application boundary", exc_info=False)
            return fallback


hip_service = HIPService()
