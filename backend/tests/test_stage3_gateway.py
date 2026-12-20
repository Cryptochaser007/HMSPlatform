"""No gateway traffic. Synthetic keys and actual FastAPI routes in a disposable DB."""
import asyncio
import json
import os
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest
from app.abdm import availability, callback_trust, callbacks
from app.abdm.client import ABDMClient, ABDMError, LiveABDMAdapter
from app.abdm.config import ABDMMode
from app.core.encryption import decrypt_field
from app.core.redis_state import get_redis
from app.core.tenant_context import current_hospital, tenant_cache_key
from app.main import app
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwk, jwt

from tests.gateway_fixtures import CLAIMS, install_trust
from tests.test_abdm_gateway_routing import gateway_settings


@pytest.fixture
def signing():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = jwk.construct(private.public_key(), algorithm="RS256").to_dict() | {"kid": "test"}

    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())

    def sign(**claims):
        return jwt.encode({**CLAIMS, **claims}, pem, algorithm="RS256", headers={"kid": "test"})

    return key, sign


async def test_token_policy_and_rotation(monkeypatch, signing):
    key, sign = signing
    now = int(time.time())
    live = LiveABDMAdapter(gateway_settings(ABDMMode.SANDBOX))
    try:
        valid = sign(exp=now + 600)
        monkeypatch.setattr(callback_trust, "trusted_profile", lambda mode: None)
        with pytest.raises(ABDMError) as absent:
            await live.verify_gateway_jwt(valid)
        assert absent.value.http_status == 503
        install_trust(monkeypatch)
        keys = AsyncMock(side_effect=[{"keys": [key | {"kid": "old"}]}, {"keys": [key]}])
        monkeypatch.setattr(live, "get_gateway_jwks", keys)
        assert (await live.verify_gateway_jwt(valid))["iss"] == CLAIMS["iss"]
        keys.assert_awaited_with(refresh=True)
        monkeypatch.setattr(live, "get_gateway_jwks", AsyncMock(return_value={"keys": [key]}))
        for token in (sign(), sign(exp=now), sign(exp=now + 600, iss="wrong"),
                      sign(exp=now + 600, aud="other"), sign(exp=now + 600, nbf=now + 60),
                      sign(exp=now + 600, iat=now + 60), sign(exp="future")):
            with pytest.raises(ABDMError) as denied:
                await live.verify_gateway_jwt(token)
            assert denied.value.http_status == 401
        for keys_list in ([key, key], [key | {"use": "enc"}], [key | {"alg": "ES256"}]):
            monkeypatch.setattr(live, "get_gateway_jwks", AsyncMock(return_value={"keys": keys_list}))
            with pytest.raises(ABDMError) as denied:
                await live.verify_gateway_jwt(valid)
            assert denied.value.http_status == 401
    finally:
        await live.close()


async def test_gateway_unauthorized_retries_only_once(monkeypatch):
    live = LiveABDMAdapter(gateway_settings(ABDMMode.SANDBOX))
    await live.close()
    calls = []

    def deny(request):
        calls.append(request.headers)
        return httpx.Response(401, json={})

    monkeypatch.setattr(live, "get_access_token", AsyncMock(side_effect=["old", "renewed"]))
    async with httpx.AsyncClient(transport=httpx.MockTransport(deny)) as http:
        live._http = http
        with pytest.raises(ABDMError) as denied:
            await live.request("POST", "/synthetic")
    assert denied.value.http_status == 401
    assert [h["authorization"] for h in calls] == ["Bearer old", "Bearer renewed"]
    assert calls[0]["request-id"] == calls[1]["request-id"]


async def test_recipient_boundary(monkeypatch):
    install_trust(monkeypatch)
    url = "https://receiver.stub.invalid/data"
    assert callback_trust.trusted_recipient(ABDMMode.SANDBOX, "STUB-HIU", url)
    assert not callback_trust.trusted_recipient(ABDMMode.SANDBOX, "EXPORT-HIU", url)
    assert not callback_trust.trusted_recipient(ABDMMode.SANDBOX, "STUB-HIU", url + "?extra")
    calls = []

    def post(request):
        calls.append(request)
        return httpx.Response(307, headers={"location": "https://different.invalid/"})

    live = LiveABDMAdapter(gateway_settings(ABDMMode.SANDBOX))
    await live.close()
    async with httpx.AsyncClient(transport=httpx.MockTransport(post)) as http:
        live._http = http
        for options in ({}, {"target": "recipient"}, {"target": "recipient", "require_auth": False}):
            with pytest.raises(ABDMError):
                await live.request("POST", url, **options)
    assert len(calls) == 1
    assert not {"authorization", "x-hip-id", "x-hiu-id", "x-bridge-id", "x-abdm-signature"} & set(calls[0].headers)


@pytest.mark.skipif(os.getenv("HMS_LOCAL_REGRESSION") != "1", reason="Requires isolated regression runner")
async def test_mounted_tenant_delivery_and_replay(monkeypatch, signing):
    key, sign = signing
    install_trust(monkeypatch)
    cfg = gateway_settings(ABDMMode.SANDBOX)
    monkeypatch.setattr(availability, "get_settings", lambda: SimpleNamespace(ABDM_ENABLED=True))
    monkeypatch.setattr(callbacks, "get_abdm_settings", lambda: cfg)
    owner = await asyncpg.connect(os.environ["STAGE1_OWNER_URL"])
    hospitals = {}
    calls = []
    entered, allow = asyncio.Event(), asyncio.Event()

    async def handle(db, payload):
        hospital = current_hospital.get()
        assert hospital
        from sqlalchemy import text
        db_scope = (await db.execute(text(
            "SELECT current_user, hms_current_hospital_id()::text, row_security_active('abdm_callback_receipts')"
        ))).one()
        assert tuple(db_scope) == ("hms_runtime", str(hospital["hospital_id"]), True)
        calls.append((hospital["hip_id"], payload["requestId"]))
        if payload.get("delay"):
            entered.set()
            await asyncio.wait_for(allow.wait(), timeout=8)
        return {"sensitive": "never returned"}

    monkeypatch.setattr(callbacks.hip_service, "on_discover", handle)
    monkeypatch.setattr(callbacks.abha_service, "handle_patient_share", handle)
    try:
        for hip, mode in (("A", "SANDBOX"), ("B", "SANDBOX"), ("C", "MOCK")):
            hospitals[hip] = await owner.fetchval("""
                INSERT INTO hospitals(name,code,slug,hip_id,hiu_id,abdm_env)
                VALUES ('Synthetic', $1, $1, $2, $3, $4) RETURNING id
            """, uuid4().hex, hip, "HIU-" + hip, mode)
        async with ABDMClient(cfg) as gateway, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            monkeypatch.setattr(callbacks, "_gateway_callback_client", gateway)
            monkeypatch.setattr(gateway._adapter, "get_gateway_jwks", AsyncMock(return_value={"keys": [key]}))
            url = "/api/v3/hip/patient/care-context/discover"
            legacy = "/api/v1/abdm/v3/hip/patient/care-context/discover"
            delivery = str(uuid4())
            now = datetime.now(UTC)
            headers = {"Authorization": "Bearer " + sign(exp=int(time.time()) + 600), "X-HIP-ID": "A",
                       "REQUEST-ID": delivery, "TIMESTAMP": now.isoformat()}
            body = {"transactionId": str(uuid4()), "delay": True}
            for path in (url, legacy):
                for change, code in (({"Authorization": "Bearer bad"}, 401), ({"X-HIP-ID": ""}, 422),
                                     ({"X-HIP-ID": "C"}, 403), ({"X-HIP-ID": "unregistered"}, 403),
                                     ({"REQUEST-ID": ""}, 422), ({"TIMESTAMP": "invalid"}, 422),
                                     ({"TIMESTAMP": (now - timedelta(hours=1)).isoformat()}, 422)):
                    assert (await http.post(path, headers=headers | change, json=body)).status_code == code
                assert (await http.post(path, headers=headers, json={"requestId": "other"})).status_code == 422
            assert not calls
            first = asyncio.create_task(http.post(url, headers=headers, json=body))
            try:
                await asyncio.wait_for(entered.wait(), timeout=6)
                duplicate = await http.post(legacy, headers=headers, json=body)
                assert duplicate.status_code == 503
            finally:
                allow.set()
                result = await first
            assert result.status_code == 202 and "sensitive" not in result.text
            retry = await http.post(legacy, headers=headers, json=body)
            assert retry.status_code == 202 and retry.json()["details"]["duplicate"]
            assert (await http.post(url, headers=headers, json={})).status_code == 409
            assert (await http.post(url, headers=headers | {"X-HIP-ID": "B"}, json=body)).status_code == 202
            share = "/api/v3/hip/patient/share"
            assert (await http.post(share, headers=headers, json=body)).status_code == 200
            assert calls == [("A", delivery), ("B", delivery), ("A", delivery)]
            assert await owner.fetchval("SELECT count(*) FROM abdm_callback_receipts WHERE hospital_id=$1",
                                        hospitals["A"]) == 2
            assert current_hospital.get() is None
            failure = AsyncMock(side_effect=OSError("storage unavailable"))
            with monkeypatch.context() as m:
                m.setattr(callbacks, "reserve_delivery", failure)
                assert (await http.post(url, headers=headers, json=body)).status_code == 503
            assert len(calls) == 3

            # Rolled back receipts must permit a real retry.
            more = headers | {"REQUEST-ID": str(uuid4())}
            with monkeypatch.context() as m:
                m.setattr(callbacks.hip_service, "on_discover", AsyncMock(side_effect=OSError()))
                assert (await http.post(url, headers=more, json={})).status_code == 503
            assert (await http.post(url, headers=more, json={})).json()["details"]["duplicate"] is False
            for stage in ("init", "confirm"):
                link = f"/api/v3/hip/link/care-context/{stage}"
                assert (await http.post(link, headers=headers, json={})).status_code == 503

            # New delivery IDs must not re-send one HIP transaction.
            transfer = "/api/v3/hip/health-information/request"
            tx = {"transactionId": str(uuid4()), "hiRequest": {"consent": {"id": "test"}}}
            push = AsyncMock(return_value={})
            monkeypatch.setattr(callbacks.hip_service, "on_data_request", push)
            assert (await http.post(transfer, headers=headers, json=tx)).status_code == 200
            again = await http.post(transfer, headers=more, json=tx)
            assert again.status_code == 200 and again.json()["details"]["duplicate"]
            conflict = await http.post(transfer, headers=headers | {"REQUEST-ID": str(uuid4())},
                                       json=tx | {"hiRequest": {"consent": {"id": "other"}}})
            assert conflict.status_code == 409
            push.assert_awaited_once()

            # The correlation must be durable before the outbound request is observed.
            redis = await get_redis()
            patient_id = str(uuid4())
            address = "synthetic@sbx"

            async def dispatch(**kwargs):
                original = kwargs["data"]["requestId"]
                pending = await redis.get(tenant_cache_key(f"abdm:hip:link-token-request:{original}"))
                assert pending and address not in pending
                assert json.loads(decrypt_field(pending))["patient"] == patient_id
                return {"status": "ACCEPTED"}

            monkeypatch.setattr(gateway, "_make_request", dispatch)
            monkeypatch.setattr(callbacks.hip_service, "_client", gateway)
            hospital = {"hospital_id": str(hospitals["A"]), "hip_id": "A", "abdm_env": "SANDBOX"}
            context = current_hospital.set(hospital)
            try:
                started = await callbacks.hip_service.generate_link_token(patient_id=patient_id, abha_address=address, demographics={})
                token_key = tenant_cache_key(f"abdm:hip:link-token:{patient_id}")
            finally:
                current_hospital.reset(context)
            generated = "/api/v3/hip/token/on-generate-token"
            issued = {"response": {"requestId": started["request_id"]}, "linkToken": "synthetic-token",
                      "abhaAddress": address}
            foreign = await http.post(generated, headers=headers | {"X-HIP-ID": "B"}, json=issued)
            assert foreign.status_code == 409
            wrong = await http.post(generated, headers=headers, json=issued | {"abhaAddress": "other@sbx"})
            assert wrong.status_code == 403 and not await redis.get(token_key)
            assert (await http.post(generated, headers=headers, json=issued)).status_code == 200
            cached = await redis.get(token_key)
            assert address not in cached and issued["linkToken"] not in cached
            assert json.loads(decrypt_field(cached))["token"] == issued["linkToken"]
            assert (await http.post(generated, headers=headers, json=issued)).json()["details"]["duplicate"]
            assert (await http.post(generated, headers=more, json=issued)).status_code == 409

            # The gateway delivers HIU notifications using an independent facility header.
            request_id = str(uuid4())
            artefact_id = str(uuid4())
            await owner.execute("""
                INSERT INTO abdm_consent_artefacts(hospital_id, consent_request_id, consent_id, role,
                    patient_abha, purpose_code, purpose_text, hiu_id, status, hi_types,
                    date_from, date_to, data_erase_at)
                VALUES ($1, $2, $2, 'HIU','test@sbx','CAREMGT','Test','HIU-A','REQUESTED',
                        '["Prescription"]',now()-interval '2 days',now()+interval '1 day',now()+interval '3 days')
            """, hospitals["A"], request_id)
            sent = AsyncMock(return_value={"status": "ACCEPTED"})
            monkeypatch.setattr(callbacks.hiu_service, "client", gateway)
            monkeypatch.setattr(gateway, "_make_request", sent)
            notify = "/api/v3/hiu/consent/request/notify"
            inbound = {"notification": {"status": "GRANTED", "consentRequestId": request_id,
                                        "consentArtefacts": [{"id": artefact_id}]}}
            hiu = {k: v for k, v in headers.items() if k != "X-HIP-ID"}
            assert (await http.post(notify, headers=hiu, json=inbound)).status_code == 422
            hiu["X-HIU-ID"] = "HIU-B"
            assert (await http.post(notify, headers=hiu, json=inbound)).status_code == 403
            sent.assert_not_awaited()
            hiu["X-HIU-ID"] = "HIU-A"
            # Legacy grants have no clinician or encounter binding. The full signed, correlated
            # request, revocation and lost ACK tests now run through test_stage6_m3.
            assert (await http.post(notify, headers=hiu, json=inbound)).status_code == 403
            sent.assert_not_awaited()
            assert (await http.post("/api/v3/health-information/transfer", headers=hiu, json={})).status_code == 503
    finally:
        await owner.close()
