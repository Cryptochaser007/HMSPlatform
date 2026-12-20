"""M1 offline regression with restricted Postgres, Redis, cookie sessions and synthetic transport."""
import base64
import os
import time
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from app.abdm import callbacks, m1_identity
from app.abdm.abha_service import ABHAService, abha_service
from app.abdm.client import ABDMClient, ABDMError
from app.abdm.config import ABDMMode
from app.core.config import get_settings
from app.core.redis_state import get_redis
from app.main import app
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from tests.gateway_fixtures import install_trust
from tests.test_abdm_gateway_routing import gateway_settings
from tests.test_patients import patient_data
from tests.test_stage3_gateway import signing  # noqa: F401

BASE = "/api/v1/abdm/abha"
PATIENTS = "/api/v1/patients/"
isolated = pytest.mark.skipif(os.getenv("HMS_LOCAL_REGRESSION") != "1", reason="Disposable runner only")


@pytest.mark.parametrize("fields", [{}, {"kycVerified": "false"}, {"kycVerified": False},
                                     {"kycVerified": True, "kycStatus": "PENDING"},
                                     {"kycVerified": True, "abdm_mode": "MOCK"}])
def test_lookup_is_not_evidence(fields):
    assert not m1_identity.positive_kyc(fields)
    profile = abha_service._parse_profile(fields)
    assert not profile.kycVerified and profile.kyc_status == "UNVERIFIED"
    assert profile.year_of_birth is None and not profile.health_id


@pytest.fixture
async def m1(auth_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "ABDM_ENABLED", True)
    cfg = gateway_settings(ABDMMode.SANDBOX)
    async with ABDMClient(cfg) as client:
        owner = await asyncpg.connect(os.environ["STAGE1_OWNER_URL"])
        try:
            hip = uuid4().hex
            actor = (await auth_client.get("/api/v1/auth/me")).json()
            hospital = await owner.fetchval("""
                UPDATE hospitals SET abdm_env='SANDBOX', hip_id=$1
                WHERE id=(SELECT hospital_id FROM users WHERE id=$2) RETURNING id
            """, hip, actor["id"])
            monkeypatch.setattr(abha_service, "_client", client)
            monkeypatch.setattr(callbacks, "get_abdm_settings", lambda: cfg)
            monkeypatch.setattr(callbacks, "_gateway_callback_client", client)
            monkeypatch.setattr(client, "record_transaction", AsyncMock())
            yield owner, client, hip, hospital
        finally:
            await owner.close()


@isolated
@pytest.mark.parametrize("scenario", ["accounts", "mismatch", "link", "conflicting_profile"])
async def test_verify_bind_and_replay(auth_client, m1, monkeypatch, scenario):
    owner, client, _hip, _hospital = m1
    monkeypatch.setattr(abha_service, "get_nha_public_certificate", AsyncMock(return_value="synthetic"))
    monkeypatch.setattr(abha_service, "encrypt_with_nha_rsa_oaep", lambda *args: "ciphertext")
    outbound = AsyncMock()
    monkeypatch.setattr(client, "_make_request", outbound)
    login = BASE + "/login/aadhaar"
    verify = login + "/verify"
    link = BASE + "/link-patient"
    post = auth_client.post
    patient = (await post(PATIENTS, json=patient_data())).json()
    second = (await post(PATIENTS, json=patient_data(phone="9123456789"))).json()
    request = {"aadhaar_number": "000000000000", "patient_id": patient["id"], "consent_given": True}
    assert (await post(login, json=request | {"consent_given": False})).status_code == 422
    assert (await post(BASE + "/aadhaar/otp", json=request | {"consent_given": False})).status_code == 422
    outbound.assert_not_awaited()
    digits, addr = str(uuid4().int)[:14], uuid4().hex + "@sbx"
    fields = {"abha_number": digits, "abha_address": addr, "patient_id": patient["id"]}
    assert (await post(link, json=fields | {"kyc_status": "VERIFIED"})).status_code == 422
    assert (await auth_client.put(PATIENTS + patient["id"], json={"abha_id": digits})).status_code == 409
    profile = {"ABHANumber": digits, "preferredAbhaAddress": addr, "dob": "20-04-1995",
               "name": "Synthetic Registry", "gender": "M", "kycVerified": True}

    async def verify_profile(accounts):
        txn = uuid4().hex
        outbound.side_effect = None
        outbound.return_value = {"txnId": txn}
        started = await post(login, json=request)
        assert started.status_code == 200, started.text
        assert "000000000000" not in str(outbound.call_args)
        assert outbound.call_args.kwargs["data"]["scope"] == ["abha-login", "aadhaar-verify"]
        payload = {"txn_id": txn, "otp": "000000"}
        assert (await post(BASE + "/mobile/verify", json=payload)).status_code == 409
        if scenario == "accounts" and len(accounts) == 0:
            outbound.side_effect = ABDMError("Incorrect OTP", http_status=422)
            assert (await post(verify, json=payload)).status_code == 422
            outbound.side_effect = None
        result = {"txnId": txn, "authResult": "success", "accounts": [a | {"status": "ACTIVE"} for a in accounts],
                  "token": "not-for-browser"}
        fetched = accounts[0] if accounts else {}
        if scenario == "conflicting_profile":
            fetched = fetched | {"ABHANumber": "00000000000000"}
        outbound.side_effect = [result, fetched]
        response = await post(verify, json=payload)
        if len(accounts) == 1:
            assert outbound.call_args.kwargs["headers"]["X-token"] == "Bearer not-for-browser"
        if scenario == "conflicting_profile":
            assert response.status_code == 409
            return {}
        assert response.status_code == 200, response.text
        assert "not-for-browser" not in response.text
        if len(accounts) == 1:
            assert (await post(verify, json=payload)).status_code == 409
        return response.json()

    if scenario == "conflicting_profile":
        await verify_profile([profile])
        assert await owner.fetchval("SELECT abha_verified_at IS NULL FROM patients WHERE id=$1", patient["id"])
        return
    if scenario == "accounts":
        for options in ([], [profile, profile], [profile | {"kycVerified": "false"}]):
            result = await verify_profile(options)
            assert not result["kycVerified"] and "verification_id" not in result
            if len(options) > 1:
                assert digits not in str(result) and addr not in str(result)
        return
    if scenario == "mismatch":
        proof = (await verify_profile([profile]))["verification_id"]
        assert (await post(link, json=fields | {"patient_id": second["id"], "verification_id": proof})).status_code == 409
        assert (await post(link, json=fields | {"verification_id": proof})).status_code == 409
        proof = (await verify_profile([profile | {"dob": "21-04-1995"}]))["verification_id"]
        assert (await post(link, json=fields | {"verification_id": proof})).status_code == 409
        return
    proof = (await verify_profile([profile]))["verification_id"]
    payload = fields | {"verification_id": proof}
    result = await post(link, json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["uhid"] == patient["uhid"] and result.json()["abha_kyc_status"] == "VERIFIED"
    assert (await post(link, json=payload)).status_code == 409
    request["patient_id"] = second["id"]
    proof = (await verify_profile([profile]))["verification_id"]
    assert (await post(link, json=payload | {"verification_id": proof, "patient_id": second["id"]})).status_code == 409
    assert await owner.fetchval("SELECT abha_id IS NULL FROM patients WHERE id=$1", second["id"])
    other = await owner.fetchval("INSERT INTO hospitals(name,code,slug) VALUES('Synthetic',$1,$1) RETURNING id",
                                 uuid4().hex)
    formatted = f"{digits[:2]}-{digits[2:6]}-{digits[6:10]}-{digits[10:]}"
    await owner.execute("""
        INSERT INTO patients(hospital_id,registration_number,first_name,last_name,date_of_birth,gender,phone,
                             abha_id,abha_address)
        SELECT $1,$2,first_name,last_name,date_of_birth,gender,phone,$3,$4 FROM patients WHERE id=$5
    """, other, uuid4().hex[:15], digits, addr, patient["id"])
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner.execute("UPDATE patients SET abha_id=$1 WHERE id=$2", formatted, second["id"])
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner.execute("UPDATE patients SET abha_address=$1 WHERE id=$2", addr.upper(), second["id"])
    assert (await post(PATIENTS + "search", json={"query": digits})).json()["total"] == 1


@isolated
async def test_share_counter_and_single_registration(auth_client, m1, signing, monkeypatch):  # noqa: F811
    owner, client, hip, _hospital = m1
    key, sign = signing
    install_trust(monkeypatch)
    monkeypatch.setattr(client._adapter, "get_gateway_jwks", AsyncMock(return_value={"keys": [key]}))
    sent = AsyncMock(return_value={})
    monkeypatch.setattr(client, "_make_request", sent)
    number, addr = str(uuid4().int)[:14], uuid4().hex + "@sbx"
    share = {"name": "Synthetic Registry", "gender": "M", "abhaNumber": number, "abhaAddress": addr,
             "yearOfBirth": "1995", "monthOfBirth": "04", "dayOfBirth": "20"}
    delivery = uuid4().hex
    body = {"intent": "PROFILE_SHARE", "metaData": {"hipId": hip, "context": "Front desk"}, "profile": {"patient": share}}
    headers = {"Authorization": "Bearer " + sign(exp=int(time.time()) + 600), "X-HIP-ID": hip,
               "REQUEST-ID": delivery, "TIMESTAMP": datetime.now(UTC).isoformat()}
    url = "/api/v3/hip/patient/share"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.post(url, headers=headers, json=body)
        assert response.status_code == 200, response.text
        assert (await http.post("/api/v1/abdm/v3/hip/patient-share", headers=headers, json=body)).json()["details"]["duplicate"]
        sent.assert_awaited_once()
        ack = sent.call_args.kwargs
        assert ack["data"]["response"]["requestId"] == delivery
        assert ack["endpoint"] == "/api/hiecm/patient-share/v3/on-share"
        lookup = PATIENTS + "registration-shares/lookup"
        row = (await auth_client.post(lookup, json={"abha_address": addr})).json()
        claim = patient_data(**row["fields"], share_profile_id=row["share_profile_id"])
        for changed in ({"abha_id": "00000000000000"}, {"first_name": "Wrong"}, {"date_of_birth": "1994-01-01"}):
            assert (await auth_client.post(PATIENTS, json=claim | changed)).status_code == 409
        result = await auth_client.post(PATIENTS, json=claim)
        assert result.status_code == 201, result.text
        assert result.json()["abha_kyc_status"] == "UNVERIFIED"
        assert (await auth_client.post(PATIENTS, json=claim)).status_code == 404
        assert (await auth_client.get(PATIENTS + "registration-shares")).json() == []
        headers["REQUEST-ID"] = uuid4().hex
        share["abhaAddress"] = "other@sbx"
        assert (await http.post(url, headers=headers, json=body)).status_code == 409
        share["abhaAddress"] = addr
        assert (await http.post(url, headers=headers, json=body)).status_code == 200
        assert await owner.fetchval("SELECT patient_id FROM abdm_share_profiles WHERE request_id=$1",
                                    headers["REQUEST-ID"]) == UUID(result.json()["id"])
        assert (await auth_client.get(PATIENTS + "registration-shares")).json() == []

        # The address-only case has no number to invent. Preserve the token if the on-share call fails.
        headers["REQUEST-ID"] = uuid4().hex
        share.update(abhaNumber=None, abhaAddress="addressonly@sbx")
        sent.side_effect = ABDMError("Unavailable", http_status=503)
        assert (await http.post(url, headers=headers, json=body)).status_code == 200
        sql = "SELECT token_number,acknowledged_at FROM abdm_share_profiles WHERE request_id=$1"
        pending = await owner.fetchrow(sql, headers["REQUEST-ID"])
        assert pending and pending["acknowledged_at"] is None
        sent.side_effect = None
        assert (await http.post(url, headers=headers, json=body)).json()["details"]["duplicate"]
        accepted = await owner.fetchrow(sql, headers["REQUEST-ID"])
        assert accepted["acknowledged_at"] and accepted["token_number"] == pending["token_number"]
        assert sent.call_args.kwargs["data"]["acknowledgement"]["profile"]["tokenNumber"] == pending["token_number"]
        lookup_response = await auth_client.post(lookup, json={"abha_address": share["abhaAddress"]})
        assert lookup_response.json()["fields"]["abha_id"] is None
        await owner.execute("UPDATE abdm_share_profiles SET expires_at=now() WHERE request_id=$1", headers["REQUEST-ID"])
        assert (await auth_client.post(lookup, json={"abha_address": share["abhaAddress"]})).status_code == 404


@isolated
async def test_expired_and_scoped_evidence():
    from app.core.tenant_context import current_hospital
    mode = ABDMMode.SANDBOX
    actor = {"hospital_id": uuid4().hex, "jti": uuid4().hex, "user_id": uuid4().hex}
    context = current_hospital.set({**actor, "abdm_env": "SANDBOX"})
    try:
        handle = uuid4().hex
        key = m1_identity._key(actor, mode, "link", handle)
        for change in ({"jti": "other"}, {"user_id": "other"}):
            assert key != m1_identity._key(actor | change, mode, "link", handle)
        with pytest.raises(HTTPException, match="hospital session"):
            m1_identity._key(actor | {"hospital_id": "other"}, mode, "link", handle)
        await m1_identity._state(key, {"patient": "synthetic"})
        redis = await get_redis()
        assert "synthetic" not in await redis.get(key)
        assert 0 < await redis.ttl(key) <= 300
        await redis.expire(key, 0)
        with pytest.raises(HTTPException, match="Verification expired"):
            await m1_identity._state(key)
    finally:
        current_hospital.reset(context)

async def test_encryption_contract(monkeypatch):
    public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    encoded = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    cert = {"publicKey": base64.b64encode(encoded).decode()}
    async with ABDMClient(gateway_settings(ABDMMode.SANDBOX)) as client:
        service = ABHAService(client)
        fetch = AsyncMock(side_effect=[cert, cert | {"encryptionAlgorithm": "unknown"},
                                       cert | {"encryptionAlgorithm": "RSA/ECB/OAEPWithSHA-1AndMGF1Padding"}])
        monkeypatch.setattr(client, "_make_request", fetch)
        for _ in range(2):
            with pytest.raises(ABDMError):
                await service.get_nha_public_certificate()
        pem = await service.get_nha_public_certificate()
        assert len(base64.b64decode(service.encrypt_with_nha_rsa_oaep("synthetic", pem))) == 256
        assert await service.get_nha_public_certificate() == pem and fetch.await_count == 3
