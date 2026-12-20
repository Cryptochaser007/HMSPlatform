"""Actual HIU staff and callback routes. Only synthetic trust and outbound transport are stubbed."""
import hashlib
import hmac
import os
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app.abdm import callback_trust, callbacks, m2_delivery
from app.abdm.client import ABDMError
from app.abdm.config import ABDM_ENDPOINTS
from app.abdm.hiu_service import HIUService
from app.abdm.m3_store import sweep_hospital
from app.core.security import hash_password
from app.main import app
from app.utils import fhir

from tests.gateway_fixtures import install_trust, provider_evidence
from tests.test_patients import patient_data
from tests.test_stage3_gateway import signing  # noqa: F401
from tests.test_stage4_m1 import m1  # noqa: F401

pytestmark = pytest.mark.skipif(os.getenv("HMS_LOCAL_REGRESSION") != "1", reason="Disposable runner only")
STAFF = "/api/v1/abdm/hiu/"
CONSENT = "/api/v3/hiu/consent/"
NOTIFY = CONSENT + "request/notify"
FETCH = CONSENT + "on-fetch"
REPLY = "/api/v3/hiu/health-information/on-request"
PUSH = "/api/v3/health-information/transfer"


@pytest.fixture
async def hiu(auth_client, m1, signing, monkeypatch):  # noqa: F811
    owner, client, _, hid = m1
    key, sign = signing
    signer = install_trust(monkeypatch)
    hiuid = uuid4().hex
    secret = os.urandom(32)

    def proof(hip, raw):
        return hmac.new(secret, hip.encode() + raw, hashlib.sha256).hexdigest()

    trust = replace(callback_trust.trusted_profile(client.mode),
                    recipient_url=lambda h: "https://stub.invalid" + PUSH if h == hiuid else None,
                    verify_peer=lambda hip, raw, headers: hmac.compare_digest(
                        proof(hip, raw), headers.get("X-HIP-Proof", "")))
    monkeypatch.setattr(callback_trust, "trusted_profile", lambda mode: trust)
    monkeypatch.setattr(client, "settings", client.settings.model_copy(update={"abdm_callback_base_url": "https://stub.invalid"}))
    monkeypatch.setattr(callbacks, "get_abdm_settings", lambda: client.settings)
    monkeypatch.setattr(client._adapter, "get_gateway_jwks", AsyncMock(return_value={"keys": [key]}))
    sent = AsyncMock(return_value={})
    monkeypatch.setattr(client, "_make_request", sent)
    monkeypatch.setattr(callbacks.hiu_service, "client", client)
    pid = (await auth_client.post("/api/v1/patients/", json=patient_data())).json()["id"]
    address, number = uuid4().hex + "@sbx", str(uuid4().int)[:14]
    await owner.execute("UPDATE hospitals SET hiu_id=$1 WHERE id=$2", hiuid, hid)
    await owner.execute("""UPDATE patients SET abha_address=$1,abha_id=$2,abha_kyc_status='VERIFIED',
                           abha_verified_at=now() WHERE id=$3""", address, number, pid)

    async def doctor(http, hospital):
        email, password = uuid4().hex + "@example.org", token_urlsafe(20)
        uid = await owner.fetchval("""INSERT INTO users(hospital_id,email,hashed_password,full_name,role,
             registration_number,is_verified,is_active) VALUES($1,$2,$3,'Synthetic Doctor','DOCTOR',$4,true,true)
             RETURNING id""", hospital, email, hash_password(password), uuid4().hex)
        await provider_evidence(owner, monkeypatch, hospital, uid, "HIU")
        login = await http.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        http.headers["X-CSRF-Token"] = http.cookies.get("csrf_token")
        return uid

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        uid = await doctor(auth_client, hid)
        visit = str(await owner.fetchval("""INSERT INTO encounters(hospital_id,patient_id,doctor_id,encounter_type,
            status,department) VALUES($1,$2,$3,'OPD','IN_PROGRESS','Test') RETURNING id""", hid, pid, uid))
        now = datetime.now(UTC)
        data = {"encounter_id": visit, "date_from": (now - timedelta(days=10)).isoformat(),
                "date_to": now.isoformat(), "data_erase_at": (now + timedelta(days=3)).isoformat(),
                "hi_types": ["Prescription"]}
        headers = {"Authorization": "Bearer " + sign(exp=int(time.time()) + 600), "X-HIU-ID": hiuid}

        async def send(path, body, expected=200, *, delivery=None, hip=None, facility=hiuid):
            request = http.build_request("POST", path, json=body, headers={
                **headers, "X-HIU-ID": facility, "REQUEST-ID": delivery or str(uuid4()),
                "TIMESTAMP": datetime.now(UTC).isoformat()})
            if hip:
                request.headers["X-HIP-Proof"] = proof(hip, request.content)
            res = await http.send(request)
            assert res.status_code == expected, (path, res.text)
            return res.json()

        async def view(name="records", expected=200, encounter=visit):
            res = await auth_client.get(STAFF + name, params={"encounter_id": encounter})
            assert res.status_code == expected, res.text
            if expected == 200:
                assert "no-store" in res.headers["cache-control"]
                return res.json()["items"]

        yield SimpleNamespace(owner=owner, hid=hid, visit=visit, pid=pid, client=client, staff=auth_client,
                              send=send, view=view, sent=sent, sign=signer, data=data, hiu=hiuid, now=now,
                              address=address, number=number, doctor=doctor, uid=uid)


async def initiate(h):
    res = await h.staff.post(STAFF + "consent/request", json=h.data)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "PENDING"
    h.local = res.json()["request_id"]
    h.gateway = str(uuid4())
    init = h.sent.await_args.kwargs["data"]
    assert init["requestId"] == h.local and init["consent"]["patient"]["id"] == h.address
    assert init["consent"]["requester"]["name"] == "Synthetic Doctor"
    await h.send(CONSENT + "request/on-init", {"response": {"requestId": h.local}, "consentRequest": {"id": h.gateway}})
    assert (await h.view("consents"))[0]["status"] == "REQUESTED"


def decision(h, status, ids=()):
    return {"notification": {"status": status, "consentRequestId": h.gateway,
                             "consentArtefacts": [{"id": cid} for cid in ids]}}


async def grant_two(h):
    await initiate(h)
    ids = [str(uuid4()), str(uuid4())]
    await h.send(NOTIFY, decision(h, "GRANTED", ids), 202)
    fetch = {c.kwargs["data"]["consentId"]: c.kwargs["data"]["requestId"] for c in h.sent.await_args_list
             if c.kwargs["endpoint"] == ABDM_ENDPOINTS["consent_fetch"]}
    assert set(fetch) == set(ids) and len(set(fetch.values())) == 2
    assert not await h.view()
    assert (await fetch_records(h, ids[0])).status_code == 403
    for i, cid in enumerate(ids):
        detail = {"consentId": cid, "patient": {"id": h.address}, "purpose": {"code": "CAREMGT"},
                  "hiu": {"id": h.hiu}, "hip": {"id": f"HIP{i}"}, "hiTypes": h.data["hi_types"],
                  "careContexts": [{"patientReference": "patient", "careContextReference": "record"}],
                  "permission": {"accessMode": "VIEW", "dateRange": {
                      "from": h.data["date_from"], "to": h.data["date_to"]},
                      "dataEraseAt": (h.now + timedelta(days=1)).isoformat()}}
        body = {"response": {"requestId": fetch[cid]}, "consent": {"consentDetail": detail, "signature": h.sign(detail)}}
        if i == 0:
            altered = detail | {"patient": {"id": "wrong@sbx"}}
            await h.send(FETCH, body | {"consent": {"consentDetail": altered, "signature": h.sign(detail)}}, 401)
            excluded = "Prescription" if "Prescription" not in h.data["hi_types"] else "DiagnosticReport"
            for change in (altered, detail | {"hiTypes": [excluded]}, detail | {"consentId": ids[1]},
                           detail | {"purpose": {"code": "BTG"}}, detail | {"hiu": {"id": "other"}}):
                await h.send(FETCH, body | {"consent": {"consentDetail": change, "signature": h.sign(change)}}, 403)
        await h.send(FETCH, body)
        h.last_fetch = body
    assert [r["status"] for r in await h.view("consents")] == ["GRANTED", "GRANTED"]
    return ids


async def fetch_records(h, cid):
    return await h.staff.post(STAFF + "health-info/fetch", json={"encounter_id": h.visit, "consent_artefact_id": cid})


async def exchange(h, cid):
    res = await fetch_records(h, cid)
    assert res.status_code == 200, res.text
    req = h.sent.await_args.kwargs["data"]
    assert req["hiRequest"]["consent"]["id"] == cid
    assert req["hiRequest"]["dataPushUrl"] == "https://stub.invalid" + PUSH
    txn = str(uuid4())
    await h.send(REPLY, {"response": {"requestId": req["requestId"]},
                         "hiRequest": {"transactionId": txn, "sessionStatus": "ACKNOWLEDGED"}})
    return txn, req["hiRequest"]["keyMaterial"]


def page(h, session, hip="HIP0", n=0, count=1, number=None, ref="record", date=None):
    txn, keys = session
    stamp = date or (h.now - timedelta(days=1)).isoformat()
    bundle = fhir.build_prescription_bundle(
        patient=fhir.build_patient_resource("patient", "Example", "MALE", "1990-01-01", abha_id=number or h.number),
        practitioner=fhir.build_practitioner_resource("clinician", "Synthetic prescriber", "REG"),
        organization=fhir.build_organization_resource("org", "Synthetic provider", hip),
        encounter=fhir.build_encounter_resource("record", "patient", "clinician", "COMPLETED", "OPD", stamp),
        medications=[fhir.build_medication_request("drug", "patient", "clinician", "record", "Test item", "unit", "Daily", 1)],
        authored_on=stamp)
    return {"transactionId": txn, "pageNumber": n, "pageCount": count, **m2_delivery.page(bundle, ref, keys)}


async def test_grants_reordered_pages_restart_replay_and_selective_revocation(hiu, monkeypatch):
    h = hiu
    first, second = await grant_two(h)
    session = await exchange(h, first)
    assert (await fetch_records(h, first)).status_code == 409
    last = page(h, session, n=1, count=2)
    await h.send(PUSH, last, 202, hip="HIP0")
    assert not await h.view()
    await h.send(PUSH, last, 202, hip="HIP0")
    await h.send(PUSH, page(h, session, n=1, count=2), 409, hip="HIP0")
    assert h.sent.await_args.kwargs["endpoint"] == ABDM_ENDPOINTS["hi_request"]
    monkeypatch.setattr(callbacks, "hiu_service", HIUService(h.client))
    delivery = str(uuid4())
    start = page(h, session, count=2)
    h.sent.side_effect = ABDMError("Lost ACK", http_status=503)
    await h.send(PUSH, start, 503, hip="HIP0", delivery=delivery)
    h.sent.side_effect = None
    assert (await h.send(PUSH, start, 202, hip="HIP0", delivery=delivery))["details"]["duplicate"]
    assert len(await h.view()) == 2
    assert await h.owner.fetchval("SELECT bool_and(record_cipher LIKE 'v1:%') FROM abdm_hiu_pages WHERE consent_id=$1", first)
    other = await exchange(h, second)
    await h.send(PUSH, page(h, other, hip="HIP1"), 202, hip="HIP1")
    assert len(await h.view()) == 3
    revoke = decision(h, "REVOKED", [first])
    rid = str(uuid4())
    h.sent.side_effect = ABDMError("Unavailable", http_status=503)
    await h.send(NOTIFY, revoke, 503, delivery=rid)
    h.sent.side_effect = None
    assert (await h.send(NOTIFY, revoke, 202, delivery=rid))["details"]["duplicate"]
    assert [r["hip_id"] for r in await h.view()] == ["HIP1"]
    assert await h.owner.fetchval("SELECT bool_and(record_cipher IS NULL) FROM abdm_hiu_pages WHERE consent_id=$1", first)
    await h.send(PUSH, start, 403, hip="HIP0")
    await h.send(NOTIFY, decision(h, "REVOKED"), 202)
    assert not await h.view()
    await h.send(FETCH, h.last_fetch, 403)
    await h.send(NOTIFY, decision(h, "GRANTED", [first]), 409)


async def test_patient_scope_decision_status_and_denial(hiu):
    h = hiu
    assert (await h.staff.post("/api/v1/registry/bridge", json={"service_type": "HIU"})).status_code == 403
    assert (await h.staff.get("/api/v1/registry/applications/" + str(uuid4()))).status_code == 403
    for change in ({"patient_abha": "other@sbx"}, {"purpose_code": "BTG"}, {"hi_types": []},
                   {"date_to": h.data["date_from"]}, {"data_erase_at": h.data["date_to"]}):
        assert (await h.staff.post(STAFF + "consent/request", json=h.data | change)).status_code == 422
    await h.owner.execute("UPDATE users SET is_verified=false WHERE id=$1", h.uid)
    assert (await h.staff.post(STAFF + "consent/request", json=h.data)).status_code == 403
    h.sent.assert_not_awaited()
    await h.owner.execute("UPDATE users SET is_verified=true WHERE id=$1", h.uid)
    await h.owner.execute("UPDATE abdm_registry_links SET active=false WHERE hospital_id=$1 AND service_type='HIU'", h.hid)
    assert (await h.staff.post(STAFF + "consent/request", json=h.data)).status_code == 403
    h.sent.assert_not_awaited()
    await h.owner.execute("UPDATE abdm_registry_links SET active=true WHERE hospital_id=$1 AND service_type='HIU'", h.hid)
    await initiate(h)
    assert (await h.staff.post(STAFF + "consents/" + h.local + "/status")).status_code == 200
    rid = h.sent.await_args.kwargs["data"]["requestId"]
    status = {"response": {"requestId": rid}, "consentRequest": {"id": h.gateway, "status": "GRANTED"}}
    await h.send(CONSENT + "request/on-status", status)
    assert (await h.view("consents"))[0]["status"] == "REQUESTED"
    await h.send(NOTIFY, decision(h, "DENIED"), 202)
    assert (await h.view("consents"))[0]["status"] == "DENIED"
    await h.send(NOTIFY, decision(h, "GRANTED", [str(uuid4())]), 409)
    assert not await h.view()


async def test_authenticated_page_must_match_patient_hip_and_grant(hiu):
    h = hiu
    first, _ = await grant_two(h)
    session = await exchange(h, first)
    good = page(h, session)
    await h.send(PUSH, good, 401)
    await h.send(PUSH, good, 401, hip="HIP1")
    await h.send(PUSH, good | {"transactionId": str(uuid4())}, 403, hip="HIP0")
    await h.send(PUSH, good | {"entries": []}, 422, hip="HIP0")
    await h.send(PUSH, good | {"pageNumber": 1}, 422, hip="HIP0")
    for change in ({"number": "other"}, {"ref": "other"}, {"hip": "wrong"},
                   {"date": (h.now - timedelta(days=30)).isoformat()}):
        await h.send(PUSH, page(h, session, **change), 422, hip="HIP0")
    for change in ({"checksum": "wrong"}, {"content": "AAAA"}):
        await h.send(PUSH, good | {"entries": [good["entries"][0] | change]}, 422, hip="HIP0")
    assert not await h.view()
    await h.send(PUSH, good, 202, hip="HIP0")
    assert (await h.view())[0]["medications"][0]["name"] == "Test item"
    await h.owner.execute("UPDATE patients SET abha_address=$1 WHERE id=$2", uuid4().hex + "@sbx", h.pid)
    assert not await h.view()


async def test_expiry_removes_received_and_unfinished_records(hiu):
    h = hiu
    first, second = await grant_two(h)
    complete = page(h, await exchange(h, first))
    await h.send(PUSH, complete, 202, hip="HIP0")
    pending = page(h, await exchange(h, second), hip="HIP1")
    assert len(await h.view()) == 1
    await h.owner.execute("UPDATE abdm_hiu_grants SET erase_at=now() WHERE hospital_id=$1", h.hid)
    await h.send(PUSH, pending, 403, hip="HIP1")
    assert (await fetch_records(h, second)).status_code == 403
    assert not await h.view()
    assert all(g["status"] == "EXPIRED" for g in await h.view("consents"))
    assert await h.owner.fetchval("""SELECT bool_and(signed_cipher IS NULL AND key_cipher IS NULL)
                                    FROM abdm_hiu_grants WHERE hospital_id=$1""", h.hid)
    assert await h.owner.fetchval("SELECT record_cipher IS NULL FROM abdm_hiu_pages WHERE consent_id=$1", first)


async def test_other_doctor_and_other_hospital_cannot_read_same_address(hiu):
    h = hiu
    first, _ = await grant_two(h)
    good = page(h, await exchange(h, first))
    await h.send(PUSH, good, 202, hip="HIP0")
    assert len(await h.view()) == 1
    await h.doctor(h.staff, h.hid)
    await h.view(expected=403)
    assert (await fetch_records(h, first)).status_code == 403
    other = uuid4().hex
    hid = await h.owner.fetchval("""INSERT INTO hospitals(name,code,slug,hiu_id,abdm_env)
                                    VALUES('Other',$1,$1,$1,'SANDBOX') RETURNING id""", other)
    await h.send(PUSH, good, 403, hip="HIP0", facility=other)
    uid = await h.doctor(h.staff, hid)
    await h.view(expected=403)
    assert (await fetch_records(h, first)).status_code == 403
    pid = (await h.staff.post("/api/v1/patients/", json=patient_data())).json()["id"]
    await h.owner.execute("""UPDATE patients SET abha_address=$1,abha_id=$2,abha_kyc_status='VERIFIED',
                             abha_verified_at=now() WHERE id=$3""", h.address, h.number, pid)
    h.visit = str(await h.owner.fetchval("""INSERT INTO encounters(hospital_id,patient_id,doctor_id,encounter_type,
        status,department) VALUES($1,$2,$3,'OPD','IN_PROGRESS','Test') RETURNING id""", hid, pid, uid))
    assert not await h.view(encounter=h.visit)
    assert not await h.view("consents", encounter=h.visit)


async def test_consult_diagnostic_and_discharge_viewer_projections(hiu):
    h = hiu
    h.data["hi_types"] = ["OPConsultation", "DiagnosticReport", "DischargeSummary"]
    first, _ = await grant_two(h)
    txn, keys = await exchange(h, first)
    stamp = (h.now - timedelta(days=1)).isoformat()
    resources = {
        "patient": fhir.build_patient_resource("patient", "Example", "MALE", "1990-01-01", abha_id=h.number),
        "practitioner": fhir.build_practitioner_resource("clinician", "Test Doctor", "REG"),
        "organization": fhir.build_organization_resource("org", "Test Hospital", "HIP0"),
        "encounter": fhir.build_encounter_resource("record", "patient", "clinician", "COMPLETED", "OPD", stamp),
    }
    consult = fhir.build_op_consult_bundle(**resources, authored_on=stamp, soap=[("Plan", "Synthetic note")])
    discharge = fhir.build_discharge_summary_bundle(**resources, summary_text="Synthetic discharge")
    diagnostic = fhir.build_diagnostic_report_bundle(**resources, observations=[],
        report=fhir.build_diagnostic_report_resource("report", "patient", "record", "Test", "Synthetic result", [], stamp))
    diagnostic["entry"][0]["resource"]["date"] = stamp
    fhir._bind_document_references(diagnostic)
    await h.send(PUSH, page(h, (txn, keys)), 422, hip="HIP0")
    for i, doc in enumerate((consult, discharge, diagnostic)):
        body = {"transactionId": txn, "pageNumber": i, "pageCount": 3, **m2_delivery.page(doc, "record", keys)}
        await h.send(PUSH, body, 202, hip="HIP0")
    visible = {r["document_type"]: r for r in await h.view()}
    assert "Plan: Synthetic note" in visible["OPConsultation"]["notes"]
    assert visible["DischargeSummary"]["notes"] == ["Synthetic discharge"]
    assert visible["DiagnosticReport"]["diagnostic_reports"][0]["conclusion"] == "Synthetic result"
    await h.owner.execute("UPDATE encounters SET status='COMPLETED' WHERE id=$1", h.visit)
    await h.view(expected=403)


async def test_incomplete_exchange_expiry_and_missing_trust(hiu, monkeypatch):
    h = hiu
    first, second = await grant_two(h)
    txn, keys = await exchange(h, first)
    await h.send(PUSH, page(h, (txn, keys), count=2), 202, hip="HIP0")
    await h.owner.execute("UPDATE abdm_hiu_grants SET key_expiry=now() WHERE consent_id=$1", first)
    await h.send(PUSH, page(h, (txn, keys), count=2, n=1), 403, hip="HIP0")
    assert not await h.view()
    assert (await fetch_records(h, first)).status_code == 409
    monkeypatch.setattr(callback_trust, "trusted_profile", lambda mode: None)
    await h.view(expected=503)
    assert (await fetch_records(h, second)).status_code == 503
    assert (await h.staff.post(STAFF + "consent/request", json=h.data)).status_code == 503


async def test_retention_after_visit_closes_without_viewer(hiu):
    h = hiu
    first, second = await grant_two(h)
    await h.send(PUSH, page(h, await exchange(h, first)), 202, hip="HIP0")
    await exchange(h, second)
    await h.owner.execute("UPDATE encounters SET status='COMPLETED' WHERE id=$1", h.visit)
    await h.owner.execute("UPDATE abdm_hiu_grants SET erase_at=now() WHERE hospital_id=$1", h.hid)
    query = "SELECT record_cipher IS NULL FROM abdm_hiu_pages WHERE consent_id=$1"
    await sweep_hospital(uuid4())
    assert not await h.owner.fetchval(query, first)
    await sweep_hospital(h.hid)
    await sweep_hospital(h.hid)
    assert await h.owner.fetchval(query, first)
    assert await h.owner.fetchval("""SELECT count(*) FROM audit_logs WHERE hospital_id=$1
                                    AND entity_type='HIU_RETIRE'""", h.hid) == 2
