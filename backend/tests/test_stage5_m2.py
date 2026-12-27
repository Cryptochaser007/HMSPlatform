"""Local provider journeys using signed synthetic gateway headers, Postgres RLS and Redis."""
import base64
import hashlib
import json
import os
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app.abdm import callback_trust, callbacks, m2_delivery, m2_linking
from app.abdm.client import ABDMError
from app.abdm.config import ABDM_ENDPOINTS
from app.abdm.fidelius import decrypt_fhir_bundle, generate_ephemeral_keypair
from app.main import app
from cryptography.exceptions import InvalidTag

from tests.gateway_fixtures import install_trust, provider_evidence
from tests.nrces_offline import check_document, check_fields
from tests.test_patients import patient_data
from tests.test_stage3_gateway import signing  # noqa: F401
from tests.test_stage4_m1 import m1  # noqa: F401

pytestmark = pytest.mark.skipif(os.getenv("HMS_LOCAL_REGRESSION") != "1", reason="Disposable runner only")
HIP = "/api/v3/hip/"
DISCOVER = HIP + "patient/care-context/discover"
INIT = HIP + "link/care-context/init"
CONFIRM = HIP + "link/care-context/confirm"
TRANSFER = HIP + "health-information/request"
CONSENT = "/api/v3/consent/request/hip/notify"


@pytest.fixture
async def journey(auth_client, m1, signing, monkeypatch):  # noqa: F811
    owner, client, hip, hid = m1
    key, sign = signing
    signature = install_trust(monkeypatch)
    monkeypatch.setattr(client._adapter, "get_gateway_jwks", AsyncMock(return_value={"keys": [key]}))
    monkeypatch.setattr(callbacks.hip_service, "_client", client)
    sms, sent = AsyncMock(return_value=True), AsyncMock(return_value={})
    monkeypatch.setattr(client, "_make_request", sent)
    monkeypatch.setattr(m2_linking, "send_otp", sms)
    clinician = await owner.fetchval("""INSERT INTO users(hospital_id,email,hashed_password,full_name,role,
        registration_number,is_verified,is_active) VALUES($1,$2,'disabled','Synthetic Doctor','DOCTOR',$3,true,true)
        RETURNING id""", hid, uuid4().hex + "@example.org", uuid4().hex)
    pid = (await auth_client.post("/api/v1/patients/", json=patient_data())).json()["id"]
    addr, txn = uuid4().hex + "@sbx", str(uuid4())
    await owner.execute("UPDATE hospitals SET hfr_facility_id=$1 WHERE id=$2", uuid4().hex, hid)
    await provider_evidence(owner, monkeypatch, hid, clinician, "HIP")
    await owner.execute("""UPDATE patients SET abha_address=$1,abha_kyc_status='VERIFIED',abha_verified_at=now()
                           WHERE id=$2""", addr, pid)
    visit = str(await owner.fetchval("""
        INSERT INTO encounters(hospital_id,patient_id,doctor_id,encounter_type,status,department)
        VALUES($1,$2,$3,'OPD','COMPLETED','Synthetic') RETURNING id
    """, hid, pid, clinician))
    rx = await owner.fetchval("""INSERT INTO prescriptions(hospital_id,encounter_id,doctor_id,status,signed_at)
                        VALUES($1,$2,$3,'SIGNED',now()) RETURNING id""", hid, visit, clinician)
    await owner.execute("""INSERT INTO prescription_items(hospital_id,prescription_id,drug_name,dosage,frequency,
        duration_days,quantity,is_substitutable) VALUES($1,$2,'Synthetic Rx','1 unit','Daily',3,3,false)""", hid, rx)
    info = {"id": addr, "name": "Synthetic Registry", "yearOfBirth": 1995, "gender": "M",
            "verifiedIdentifiers": [{"type": "MOBILE", "value": patient_data()["phone"]}]}
    headers = {"Authorization": "Bearer " + sign(exp=int(time.time()) + 600), "X-HIP-ID": hip}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        async def send(path, body, expected, *, delivery=None, facility=hip):
            response = await http.post(path, json=body, headers={
                **headers, "X-HIP-ID": facility, "REQUEST-ID": delivery or str(uuid4()),
                "TIMESTAMP": datetime.now(UTC).isoformat(),
            })
            assert response.status_code == expected, response.text
            return response.json()
        yield owner, send, sent, sms, info, txn, visit, pid, hip, signature


async def begin(journey):
    _owner, send, sent, sms, info, txn, visit, pid, _hip, _ = journey
    await send(DISCOVER, {"transactionId": txn, "patient": info}, 202)
    selected = sent.await_args.kwargs["data"]["patient"]
    assert selected[0]["referenceNumber"] == pid and selected[0]["careContexts"][0]["referenceNumber"] == visit
    assert selected[0]["hiType"] == "Prescription"
    body = {"transactionId": txn, "abhaAddress": info["id"], "patient": selected}
    await send(INIT, body | {"patient": [selected[0] | {"careContexts": [{"referenceNumber": str(uuid4())}]}]}, 409)
    sms.assert_not_awaited()
    await send(INIT, body, 200)
    assert sms.await_args.args[0] == patient_data()["phone"]
    ref = sent.await_args.kwargs["data"]["link"]["referenceNumber"]
    return {"confirmation": {"linkRefNumber": ref, "token": int(sms.await_args.args[1])}}


async def test_patient_link_scope_wrong_otp_success_and_replay(journey):
    owner, send, sent, _sms, info, txn, visit, _pid, _hip, _ = journey
    await send(DISCOVER, {"transactionId": txn, "patient": info | {"name": "Someone Else"}}, 202)
    assert "patient" not in sent.await_args.kwargs["data"]
    body = await begin(journey)
    other = uuid4().hex
    await owner.execute("""INSERT INTO hospitals(name,code,slug,hip_id,abdm_env)
        VALUES ('Other',$1,$1,$1,'SANDBOX')""", other)
    await send(CONFIRM, body, 409, facility=other)
    await send(CONFIRM, body | {"transactionId": str(uuid4())}, 409)
    wrong = {"confirmation": body["confirmation"] | {"token": 1000000 - body["confirmation"]["token"] + 1}}
    await send(CONFIRM, wrong, 200)
    assert "error" in sent.await_args.kwargs["data"]
    query = "SELECT count(*) FROM abdm_care_context_links WHERE care_context_ref=$1 AND status='LINKED'"
    assert await owner.fetchval(query, visit) == 0
    delivery = str(uuid4())
    await send(CONFIRM, body, 200, delivery=delivery)
    assert (await send(CONFIRM, body, 200, delivery=delivery))["details"]["duplicate"]
    await send(CONFIRM, body, 409)
    assert await owner.fetchval(query, visit) == 1
    await send(DISCOVER, {"transactionId": str(uuid4()), "patient": info}, 202)
    assert "patient" not in sent.await_args.kwargs["data"]


@pytest.mark.parametrize("reason", ["expired", "locked", "revoked", "failed_dispatch"])
async def test_challenge_rejection(journey, reason):
    owner, send, sent, _sms, _info, txn, visit, pid, _hip, _ = journey
    body = await begin(journey)
    if reason == "expired":
        await owner.execute("UPDATE abdm_link_sessions SET expires_at=now() WHERE transaction_id=$1", txn)
    elif reason == "locked":
        for _ in range(5):
            await send(CONFIRM, {"confirmation": body["confirmation"] | {"token": "invalid"}}, 200)
    elif reason == "revoked":
        await owner.execute("UPDATE patients SET abha_kyc_status='UNVERIFIED' WHERE id=$1", pid)
    else:
        sent.side_effect = ABDMError("Synthetic outage", http_status=503)
    await send(CONFIRM, body, 503 if reason == "failed_dispatch" else 409)
    assert not await owner.fetchval("SELECT 1 FROM abdm_care_context_links WHERE care_context_ref=$1", visit)


async def test_hip_initiated_verification_and_token_reuse(journey, auth_client):
    owner, send, sent, _sms, info, _txn, visit, pid, _hip, _ = journey
    data = {"patient_id": pid, "abha_address": info["id"]}
    url = HIP + "link/token"
    assert (await auth_client.post(url, json=data | {"patient_id": str(uuid4())})).status_code == 409
    response = await auth_client.post(url, json=data)
    assert response.status_code == 200, response.text
    assert sent.await_args.kwargs["data"]["yearOfBirth"] == 1995
    await send(HIP + "token/on-generate-token", {"response": {"requestId": response.json()["request_id"]},
               "abhaAddress": info["id"], "linkToken": "local-link-only"}, 200)
    assert (await auth_client.post(url, json=data)).json()["status"] == "TOKEN_AVAILABLE"
    sent.assert_awaited_once()
    link = HIP + "link/carecontext"
    data["care_contexts"] = [{"referenceNumber": str(uuid4())}]
    assert (await auth_client.post(link, json=data)).status_code == 409
    data["care_contexts"] = [{"referenceNumber": visit, "display": "Untrusted text"}]
    result = await auth_client.post(link, json=data)
    assert result.status_code == 200, result.text
    call = sent.await_args.kwargs
    assert "local-link-only" not in str(call["data"]) and "Untrusted text" not in str(call["data"])
    assert call["headers"]["X-LINK-TOKEN"] == "local-link-only"
    assert call["data"]["patient"][0]["hiType"] == "Prescription"
    assert (await auth_client.post(link, json=data)).status_code == 409
    await send("/api/v3/link/on_carecontext", {"response": {"requestId": result.json()["request_id"]},
               "status": "SUCCESS", "abhaAddress": info["id"]}, 200)
    assert await owner.fetchval("SELECT status FROM abdm_care_context_links WHERE care_context_ref=$1", visit) == "LINKED"


@pytest.mark.parametrize("consult", [True, False])
async def test_grant_delivery_retry_and_revocation(journey, consult):
    owner, send, sent, _sms, info, _txn, visit, pid, hip, sign = journey
    await send(CONFIRM, await begin(journey), 200)
    if consult:
        await owner.execute("""
            INSERT INTO clinical_notes (hospital_id,encounter_id,author_id,note_type,assessment,subjective,
                objective,plan,icd_codes,vitals,finalized_at)
            SELECT hospital_id,id,doctor_id,'SOAP','Synthetic <assessment>','Synthetic & subjective',
                'Objective','Signed plan','["Z00.0"]','{"pulse":78}',now() FROM encounters WHERE id=$1
        """, visit)
        await owner.execute("""
            INSERT INTO clinical_notes (hospital_id,encounter_id,author_id,note_type,assessment,icd_codes)
            SELECT hospital_id,id,doctor_id,'SOAP','Draft excluded','["Z00.1"]' FROM encounters WHERE id=$1
        """, visit)
    now = datetime.now(UTC)
    cid = str(uuid4())
    detail = {"consentId": cid, "patient": {"id": info["id"]}, "hip": {"id": hip}, "hiu": {"id": "STUB-HIU"},
              "hiTypes": ["OPConsultation" if consult else "Prescription"],
              "careContexts": [{"careContextReference": visit, "patientReference": pid}],
              "permission": {"dateRange": {"from": (now - timedelta(days=1)).isoformat(), "to": now.isoformat()},
                             "dataEraseAt": (now + timedelta(days=1)).isoformat()}}
    grant = {"notification": {"consentId": cid, "status": "GRANTED", "signature": sign(detail), "consentDetail": detail}}
    await send(CONSENT, grant, 200)
    assert sent.await_args.kwargs["data"]["response"]["requestId"]
    recipient = generate_ephemeral_keypair()
    request = {"transactionId": str(uuid4()), "hiRequest": {"consent": {"id": cid},
               "dateRange": detail["permission"]["dateRange"],
               "dataPushUrl": "https://receiver.stub.invalid/data", "keyMaterial": recipient.to_key_material()}}
    pages = []
    other_id = str(uuid4())
    wrong = detail | {"consentId": other_id, "careContexts": [
        {"careContextReference": visit, "patientReference": str(uuid4())}]}
    await send(CONSENT, {"notification": {"consentId": other_id, "status": "GRANTED",
               "signature": sign(wrong), "consentDetail": wrong}}, 200)
    sent.reset_mock()
    update_author = """UPDATE hpr_practitioners SET registry_status=$2
                       WHERE user_id=(SELECT doctor_id FROM encounters WHERE id=$1)"""
    await owner.execute(update_author, visit, "SUSPENDED")
    await send(TRANSFER, request, 403)
    sent.assert_not_awaited()
    await owner.execute(update_author, visit, "VERIFIED")
    await send(TRANSFER, request | {"hiRequest": request["hiRequest"] | {"consent": {"id": other_id}}}, 403)
    sent.assert_not_awaited()
    await send(TRANSFER, request | {"hiRequest": request["hiRequest"] | {"dateRange": None}}, 422)
    for bad in ({"nonce": "bad"}, {"curve": "bad"}, {"cryptoAlg": "bad"}):
        info_request = request["hiRequest"]
        await send(TRANSFER, request | {"hiRequest": info_request | {"keyMaterial": info_request["keyMaterial"] | bad}}, 422)
    async def gateway(**kwargs):
        if kwargs.get("target") == "recipient":
            pages.append(kwargs["data"])
        if kwargs["endpoint"] == ABDM_ENDPOINTS["hi_notify"]:
            raise ABDMError("Notification unavailable", http_status=503)
        return {}
    sent.side_effect = gateway
    await send(TRANSFER, request, 503)
    sent.side_effect = None
    sent.reset_mock()
    changed = request["hiRequest"] | {"keyMaterial": generate_ephemeral_keypair().to_key_material()}
    await send(TRANSFER, request | {"hiRequest": changed}, 409)
    sent.assert_not_awaited()
    await send(TRANSFER, request, 200)
    sent.assert_awaited_once()
    assert sent.await_args.kwargs["endpoint"] == ABDM_ENDPOINTS["hi_notify"]
    assert len(pages) == 1
    entry = pages[0]["entries"][0]
    clear = decrypt_fhir_bundle(entry["content"], pages[0]["keyMaterial"], recipient)
    assert pages[0]["pageNumber"] == 0 and pages[0]["pageCount"] == 1
    assert hashlib.md5(clear.encode(), usedforsecurity=False).hexdigest() == entry["checksum"]
    doc = json.loads(clear)
    check_document(doc)
    if consult:
        assert "Draft excluded" not in clear and "Signed plan" in clear and "&lt;assessment&gt;" in clear
        assert "8867-4" in clear and "Z00.0" in clear
    med, = [r["resource"] for r in doc["entry"] if r["resource"]["resourceType"] == "MedicationRequest"]
    assert med["dispenseRequest"]["quantity"]["value"] == 3 and med["dosageInstruction"][0]["route"]["text"] == "Oral"
    assert med["substitution"]["allowedBoolean"] is False
    await send(CONSENT, {"notification": {"consentId": cid, "status": "REVOKED"}}, 200)
    sent.reset_mock()
    await send(TRANSFER, request | {"transactionId": str(uuid4())}, 403)
    sent.assert_not_awaited()


def test_optional_container_required_child():
    rules = [{"id": "Encounter.location.location", "path": "Encounter.location.location", "min": 1, "max": "1"}]
    check_fields({}, rules)
    check_fields({"location": [{"location": {"reference": "Location/1"}}]}, rules)
    with pytest.raises(AssertionError, match="Encounter.location.location"):
        check_fields({"location": [{}]}, rules)


async def test_bearer_only_for_pinned_phr(journey, m1, monkeypatch):  # noqa: F811
    from dataclasses import replace

    adapter = m1[1]._adapter
    url = "https://receiver.stub.invalid/data"
    profile = callback_trust.trusted_profile(adapter.settings.abdm_env)
    monkeypatch.setattr(callback_trust, "trusted_profile", lambda mode: replace(profile, phr_push_url=url))
    monkeypatch.setattr(adapter, "get_access_token", AsyncMock(return_value="synthetic"))
    calls = []
    def receive(request):
        calls.append(request.headers.get("authorization"))
        return httpx.Response(202)
    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http:
        monkeypatch.setattr(adapter, "_http", http)
        for destination in (url, url + "/different"):
            await adapter.request("POST", destination, target="recipient", require_auth=False, data={})
    assert calls == ["Bearer synthetic", None]


def test_independent_recipient_and_tamper():
    # Synthetic Weierstrass generator (recipient scalar 1). The shared x is the sender's public x.
    # Reconstruct HKDF with HMAC instead of using the production decryption path.
    import hmac

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    point = bytes.fromhex("04" + "2aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaad245a"
                         + "20ae19a1b8a086b4e01edd2c7748d14c923d4d7e6d7c61b229e9c5a27eced3d9")
    keys = {"nonce": base64.b64encode(bytes(32)).decode(),
            "dhPublicKey": {"keyValue": base64.b64encode(point).decode()}}
    page = m2_delivery.page({"synthetic": True}, "visit", keys)
    material = page["keyMaterial"]
    shared = base64.b64decode(material["dhPublicKey"]["keyValue"])[-64:-32]
    nonce = base64.b64decode(material["nonce"])
    prk = hmac.digest(nonce[:20], shared, "sha256")
    aes = AESGCM(hmac.digest(prk, bytes([1]), "sha256"))
    blob = base64.b64decode(page["entries"][0]["content"])
    assert json.loads(aes.decrypt(nonce[20:], blob, None)) == {"synthetic": True}
    with pytest.raises(InvalidTag):
        aes.decrypt(nonce[20:], blob[:-1] + bytes([blob[-1] ^ 1]), None)


async def test_optional_soap_discovery_uses_latest_exportable_note(journey):
    owner, send, sent, _, info, txn, visit, *_ = journey
    for codes in ('[]', '["Z00.0"]'):
        other = await owner.fetchval("""
            INSERT INTO encounters(hospital_id,patient_id,doctor_id,encounter_type,status,department)
            SELECT hospital_id,patient_id,doctor_id,'OPD','COMPLETED',department FROM encounters
            WHERE id=$1 RETURNING id
        """, visit)
        await owner.execute("""
            INSERT INTO clinical_notes(hospital_id,encounter_id,author_id,note_type,assessment,icd_codes,finalized_at)
            SELECT hospital_id,id,doctor_id,'SOAP','Synthetic',$2::jsonb,now() FROM encounters WHERE id=$1
        """, other, codes)
    await send(DISCOVER, {"transactionId": txn, "patient": info}, 202)
    groups = sent.await_args.kwargs["data"]["patient"]
    assert {(g["hiType"], c["referenceNumber"]) for g in groups for c in g["careContexts"]} == {
        ("OPConsultation", str(other)), ("Prescription", visit),
    }
