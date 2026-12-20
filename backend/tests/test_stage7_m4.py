"""M4 rehearsal. Synthetic normalized connector, actual cookie sessions, routes and PostgreSQL RLS."""
import os
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.abdm import m4_evidence, m4_registry
from app.core import database
from app.core.tenant_context import current_hospital
from app.core.wasa_security import mask_pii_dict
from fastapi import HTTPException

from tests.test_stage4_m1 import m1  # noqa: F401

pytestmark = pytest.mark.skipif(os.getenv("HMS_LOCAL_REGRESSION") != "1", reason="Disposable runner only")
BASE = "/api/v1/registry/"
HFR = BASE + "hfr/sync"
HPR = BASE + "hpr/sync"
BRIDGE = BASE + "bridge"


@pytest.fixture
async def registry(m1, auth_client, monkeypatch):  # noqa: F811
    owner, _, hip, hid = m1
    facility, hiu, registration = uuid4().hex, uuid4().hex, uuid4().hex
    await owner.execute("UPDATE hospitals SET hiu_id=$1,hfr_facility_id=$2 WHERE id=$3", hiu, facility, hid)
    doctor = await owner.fetchval("""INSERT INTO users(hospital_id,email,hashed_password,full_name,role,
        registration_number,is_verified,is_active) VALUES($1,$2,'disabled','Synthetic Doctor','DOCTOR',$3,true,true)
        RETURNING id""", hid, uuid4().hex + "@example.org", registration)
    h = SimpleNamespace(owner=owner, staff=auth_client, hid=hid, uid=doctor, calls=[], failure=None, overrides={},
                        facility=facility, credentials={"registration_number": registration, "council": "REG-1"})
    h.fac = {"facility_id": facility, "name": "Synthetic Hospital", "facility_type": "H1", "address": "Test",
             "ownership": "SYN", "status": "ACTIVE", "verified": True}
    h.doc = {**h.credentials, "hpr_id": uuid4().hex, "name": "Synthetic Doctor", "qualification": "Q1",
             "status": "VERIFIED", "verified": True}
    h.active = {"HIP": False, "HIU": False}

    async def exchange(operation, payload):
        h.calls.append((operation, payload))
        if h.failure:
            raise h.failure
        items = []
        result = {"requestId": payload["requestId"], "success": True, "hospitalId": str(hid),
                  "mode": "SANDBOX", "bridgeId": "test-bridge"}
        if operation == "facility.search":
            items = [h.fac]
        elif operation in ("professional.lookup", "professional.search"):
            items = [h.doc]
        elif operation == "bridge.update":
            link, = payload["HRP"]
            assert payload["facilityId"] == facility and link["bridgeId"] == "test-bridge"
            h.active[link["type"]] = link["active"]
        elif operation == "bridge.read":
            kind = payload["type"]
            items = [{"facilityId": facility, "bridgeId": "test-bridge", "type": kind, "hipName": h.fac["name"],
                      "serviceId": hip if kind == "HIP" else hiu, "active": h.active[kind]}]
        else:
            return result | h.workflow(operation, payload)
        return result | {"items": items, "total": len(items)} | h.overrides

    h.adapter = m4_registry.Binding(str(hid), "SANDBOX", facility, "test-bridge", hip, hiu, exchange)
    monkeypatch.setattr(m4_registry, "connector_for", lambda hospital, mode: h.adapter)

    async def sync_facility():
        return await auth_client.post(HFR, params={"facility_id": facility})

    async def sync_doctor():
        return await auth_client.post(HPR, json=h.credentials)

    async def permission(kind):
        token = current_hospital.set({"hospital_id": str(hid), "abdm_env": "SANDBOX", "hfr_facility_id": facility,
                                      "hip_id": hip, "hiu_id": hiu})
        try:
            async with database.async_session_factory.begin() as db:
                await database.set_db_scope(db, str(hid))
                await m4_evidence.require_exchange(db, kind, {str(doctor)})
        finally:
            current_hospital.reset(token)

    h.sync_facility, h.sync_doctor, h.permission = sync_facility, sync_doctor, permission
    yield h


async def test_rejections_never_manufacture_registry_records(registry):
    h = registry
    for sync, item in ((h.sync_facility, h.fac), (h.sync_doctor, h.doc)):
        h.failure = TimeoutError("synthetic transport failure")
        res = await sync()
        assert res.status_code == 503 and "synthetic transport failure" not in res.text
        h.failure = None
        for fields, code in (({"items": []}, 404), ({"items": [item, item]}, 409), ({"total": 2}, 409),
                             ({"items": [{}]}, 502), ({"success": False}, 502), ({"error": "refused"}, 502),
                             ({"mode": "MOCK"}, 502), ({"simulated": True}, 502), ({"requestId": "wrong"}, 502),
                             ({"items": [item | {"verified": "true"}]}, 502),
                             ({"items": [item | {"status": "SUSPENDED"}]}, 409)):
            h.overrides = fields
            assert (await sync()).status_code == code, fields
    h.overrides = {}
    for field in ("council", "registration_number", "name"):
        h.overrides = {"items": [h.doc | {field: "other"}]}
        assert (await h.sync_doctor()).status_code == 409
    h.overrides = {"items": [h.fac | {"facility_id": "other"}]}
    assert (await h.sync_facility()).status_code == 409
    assert not await h.owner.fetchval("SELECT 1 FROM hfr_facilities WHERE hospital_id=$1", h.hid)
    assert not await h.owner.fetchval("SELECT 1 FROM hpr_practitioners WHERE hospital_id=$1", h.hid)


async def verified(h):
    for _ in range(2):
        a, b = await h.sync_facility(), await h.sync_doctor()
        assert a.status_code == b.status_code == 202, (a.text, b.text)
        assert a.json()["registry_status"] == "ACTIVE" and b.json()["registry_status"] == "VERIFIED"
    assert await h.owner.fetchval("SELECT count(*) FROM hfr_facilities WHERE hospital_id=$1", h.hid) == 1
    assert await h.owner.fetchval("SELECT user_id FROM hpr_practitioners WHERE hospital_id=$1", h.hid) == h.uid
    assert len({p["requestId"] for _, p in h.calls}) == len(h.calls)


async def test_independent_bridge_activation_readback_and_deactivation(registry):
    h = registry
    await verified(h)
    with pytest.raises(HTTPException):
        await h.permission("HIP")
    link = {"service_type": "HIP", "active": True}
    assert (await h.staff.post(BRIDGE, json=link)).status_code == 422
    link["confirm"] = True
    res = await h.staff.post(BRIDGE, json=link)
    assert res.status_code == 200 and res.json()["active"] is True, res.text
    await h.permission("HIP")
    with pytest.raises(HTTPException):
        await h.permission("HIU")
    await h.staff.post(BRIDGE, json=link | {"service_type": "HIU"})
    await h.permission("HIU")
    assert (await h.staff.post(BRIDGE, json=link | {"active": False})).json()["active"] is False
    with pytest.raises(HTTPException):
        await h.permission("HIP")
    await h.permission("HIU")
    h.overrides = {"items": [{"facilityId": h.facility, "bridgeId": "unrelated", "type": "HIU",
                              "hipName": h.fac["name"], "serviceId": h.adapter.hiu, "active": True}]}
    assert (await h.staff.post(BRIDGE, json={"service_type": "HIU"})).status_code == 409
    with pytest.raises(HTTPException):
        await h.permission("HIU")
    assert await h.owner.fetchval("SELECT count(*) FROM audit_logs WHERE hospital_id=$1 AND entity_type='M4_BRIDGE_HIU'",
                                  h.hid) == 2


async def test_scope_unavailable_legacy_stale_and_suspended(registry):
    h = registry
    binding = h.adapter
    h.adapter = replace(binding, hospital=str(uuid4()))
    assert (await h.sync_facility()).status_code == 403
    h.adapter = None
    assert (await h.sync_doctor()).status_code == 503
    h.adapter = binding
    assert (await h.staff.post(HFR, params={"facility_id": "outside"})).status_code == 403
    assert not h.calls
    await verified(h)
    await h.staff.post(BRIDGE, json={"service_type": "HIP", "active": True, "confirm": True})
    await h.permission("HIP")
    for sync in (h.sync_facility, h.sync_doctor):
        h.failure = TimeoutError()
        assert (await sync()).status_code == 503
        with pytest.raises(HTTPException):
            await h.permission("HIP")
        h.failure = None
        assert (await sync()).status_code == 202
        await h.permission("HIP")
    for assignment in ("synced_at=now()-interval '2 days'", "source_payload='{}'"):
        await h.owner.execute("UPDATE hpr_practitioners SET " + assignment + " WHERE hospital_id=$1", h.hid)
        with pytest.raises(HTTPException):
            await h.permission("HIP")
        await h.sync_doctor()
    h.doc["status"] = "SUSPENDED"
    assert (await h.sync_doctor()).json()["registry_status"] == "UNVERIFIED"
    with pytest.raises(HTTPException):
        await h.permission("HIP")
    h.doc["status"] = "VERIFIED"
    await h.sync_doctor()
    h.fac["verified"] = False
    assert (await h.sync_facility()).json()["registry_status"] == "UNVERIFIED"
    with pytest.raises(HTTPException):
        await h.permission("HIP")
    async with database.async_session_factory.begin() as db:
        from sqlalchemy import text
        await database.set_db_scope(db, str(uuid4()))
        for table in ("hfr_facilities", "hpr_practitioners", "abdm_registry_links"):
            assert not await db.scalar(text(f"SELECT 1 FROM {table} WHERE hospital_id=:hid"), {"hid": h.hid})


@pytest.mark.parametrize("kind", ["HFR", "HPR"])
async def test_registration_review_submit_reconcile(registry, kind):
    h = registry
    url = BASE + "applications"
    receipt = {"kind": kind, "trackingId": uuid4().hex, "status": "SUBMITTED"}
    identity = {"userId": str(h.uid), "hprId": h.doc["hpr_id"], "registrationNumber": h.doc["registration_number"],
                "council": "REG-1", "authenticated": True, "contactVerified": True,
                "expiresAt": 4102444800, "hprToken": "synthetic-transient"}
    revision = {"revision": None, "exists": False, "owned": True}
    codes = {"ownership": ["SYN"], "facility_type": ["H1"], "qualification": ["Q1"], "council": ["REG-1"]}

    def workflow(operation, payload):
        if operation == "master.codes":
            return {"codes": codes}
        if operation == "registration.lookup":
            return revision | {"targetId": payload["targetId"]}
        if operation == "professional.identity":
            return {"items": [identity], "total": 1}
        if operation == "registration.submit":
            assert payload["idempotencyKey"] == payload["applicationId"]
            if kind == "HPR":
                assert payload["hprToken"] == "synthetic-transient"
            receipt.update(applicationId=payload["applicationId"], targetId=payload["targetId"])
        else:
            assert operation == "registration.status"
        return {"items": [receipt], "total": 1}

    h.workflow = workflow
    if kind == "HFR":
        form = {"kind": kind, "action": "CREATE", "name": h.fac["name"], "facility_type": "H1",
                "ownership": "SYN", "inpatient": True, "beds": 10, "address": "Synthetic", "pincode": "400001"}
        assert (await h.staff.post(url, json=form | {"beds": 0})).status_code == 422
        assert (await h.staff.post(url, json=form | {"ownership": "unknown"})).status_code == 422
    else:
        form = {"kind": kind, "action": "CREATE", "name": h.doc["name"], "qualification": "Q1",
                "hpr_id": h.doc["hpr_id"], **h.credentials, "consent": True}
        assert (await h.staff.post(url, json=form | {"consent": False})).status_code == 403
        assert (await h.staff.post(url, json=form | {"hprToken": "forged"})).status_code == 422
    res = await h.staff.post(url, json=form)
    assert res.status_code == 201 and res.json()["state"] == "DRAFT", res.text
    assert (await h.staff.post(url, json=form)).status_code == 409
    key = res.json()["id"]
    path = url + "/" + key
    assert (await h.staff.get(path)).json()["form"] == form
    saved = await h.owner.fetchval("SELECT encrypted_form FROM abdm_registry_drafts WHERE id=$1", key)
    assert saved.startswith("v1:") and "Synthetic" not in saved
    async with database.async_session_factory.begin() as db:
        from sqlalchemy import text
        await database.set_db_scope(db, str(uuid4()))
        assert not await db.scalar(text("SELECT 1 FROM abdm_registry_drafts WHERE id=:id"), {"id": key})
    safe = mask_pii_dict({"data": identity, "receipt": receipt})
    assert safe["data"]["hprToken"] == safe["data"]["registrationNumber"] == safe["receipt"]["trackingId"] == "[REDACTED]"
    submit = path + "/submit"
    data = {"version": 1, "confirm": True}
    assert (await h.staff.post(path + "/refresh")).status_code == 409
    assert (await h.staff.post(submit, json=data | {"confirm": False})).status_code == 422
    assert (await h.staff.post(submit, json=data | {"version": 2})).status_code == 409
    revision["exists"] = True
    assert (await h.staff.post(submit, json=data)).status_code == 409
    revision["exists"] = False
    if kind == "HPR":
        for field, value in (("contactVerified", False), ("expiresAt", 1), ("userId", str(uuid4()))):
            original = identity[field]
            identity[field] = value
            assert (await h.staff.post(submit, json=data)).status_code == 403
            identity[field] = original
    for _ in range(2):
        response = await h.staff.post(submit, json=data)
        assert response.json()["state"] == "SUBMITTED" and "synthetic-transient" not in response.text
    assert sum(op == "registration.submit" for op, _ in h.calls) == 1
    receipt["status"] = "APPROVED"
    track = receipt["trackingId"]
    receipt["trackingId"] = "unrelated"
    assert (await h.staff.post(path + "/refresh")).status_code == 409
    receipt["trackingId"] = track
    assert (await h.staff.post(path + "/refresh")).json()["state"] == "APPROVED"
    assert "form" not in (await h.staff.get(path)).json()
    for table in ("hfr_facilities", "hpr_practitioners"):
        assert not await h.owner.fetchval(f"SELECT 1 FROM {table} WHERE hospital_id=$1", h.hid)
    await verified(h)
    revision.update(exists=True, revision="v3")
    updated = await h.staff.post(url, json=form | {"action": "UPDATE", "revision": "v2"})
    path = url + "/" + updated.json()["id"]
    assert (await h.staff.post(path + "/submit", json=data)).status_code == 409
    correction = {"version": 1, "form": form | {"action": "UPDATE", "revision": "v3"}}
    assert (await h.staff.put(path, json=correction)).json()["version"] == 2
    assert (await h.staff.put(path, json=correction)).status_code == 409
    data["version"] = 2
    receipt.update(status="SUBMITTED", trackingId=uuid4().hex)
    assert (await h.staff.post(path + "/submit", json=data)).json()["state"] == "SUBMITTED"
    assert (await h.staff.put(path, json=correction | {"version": 3})).status_code == 409
    receipt["status"] = "REJECTED"
    assert (await h.staff.post(path + "/refresh")).json()["state"] == "REJECTED"
    assert await h.owner.fetchval("SELECT registry_status FROM hfr_facilities WHERE hospital_id=$1", h.hid) == "ACTIVE"
    assert await h.owner.fetchval("SELECT registry_status FROM hpr_practitioners WHERE hospital_id=$1", h.hid) == "VERIFIED"
