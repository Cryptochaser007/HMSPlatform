"""Mounted, restricted-role journeys using the disposable MVP runner."""
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import asyncpg
import pytest
from app.abdm.client import ABDMClient
from app.core.config import get_settings
from app.main import app
from httpx import ASGITransport, AsyncClient

from tests.test_billing_workflow import BILLING, OWNER, call, invite, setup_visit, tariff, tenant

pytestmark = pytest.mark.skipif(
    not OWNER or os.getenv("HMS_LOCAL_REGRESSION") != "1", reason="Use scripts/run_mvp_regression.py",
)


async def test_patient_detail_read_edit_permissions_and_hospital_isolation():
    assert not get_settings().ABDM_ENABLED
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as reader,
        AsyncClient(transport=transport, base_url="http://test") as outsider,
    ):
        await tenant(admin)
        await tenant(outsider)
        await invite(admin, reader, "BILLING_CLERK")
        created = await call(admin, "POST", "/api/v1/patients/", {
            "first_name": "Synthetic", "last_name": "Viewer", "date_of_birth": "1992-04-10",
            "gender": "OTHER", "phone": "9990001100", "state": "Maharashtra", "district": "Mumbai",
            "privacy_consent": True, "city": "Mumbai",
        }, 201)
        url = "/api/v1/patients/" + created["id"]
        summary = await call(reader, "GET", url)
        assert summary["id"] == created["id"] and summary["uhid"] == created["uhid"]
        assert "pan_number" not in summary and "insurance_info" not in summary and not summary["abha_id"]
        await call(reader, "GET", url + "/registration", status=403)
        await call(reader, "PUT", url, {"city": "Denied"}, 403)
        await call(outsider, "GET", url, status=404)
        await call(outsider, "GET", url + "/registration", status=404)
        await call(outsider, "PUT", url, {"city": "Denied"}, 404)
        assert (await call(admin, "GET", url + "/registration"))["city"] == "Mumbai"
        await call(admin, "PUT", url, {"city": "Pune"})
        after = await call(reader, "GET", url)
        assert after["city"] == "Pune" and after["uhid"] == summary["uhid"]


async def test_walk_in_queue_shows_assigned_doctor_to_reader_in_same_hospital_only():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
        AsyncClient(transport=transport, base_url="http://test") as nurse,
        AsyncClient(transport=transport, base_url="http://test") as outsider,
    ):
        await tenant(admin)
        await tenant(outsider)
        assigned = await invite(admin, doctor, "DOCTOR")
        await invite(admin, nurse, "NURSE")
        _, visit = await setup_visit(admin, assigned)
        base = "/api/v1/encounters/"
        today = base + "counter/" + visit["patient_id"] + "/today"
        assert (await call(admin, "GET", today))[0]["id"] == visit["id"]
        assert await call(outsider, "GET", today) == []
        assert (await nurse.get(today)).status_code == 403
        walk = {key: visit[key] for key in ("doctor_id", "patient_id", "department", "encounter_type")}
        assert (await admin.post(base, json={**walk, "counter_walk_in": True})).status_code == 409
        card = base + visit["id"] + "/opd-card.pdf"
        assert (await nurse.get(card)).status_code == 403
        assert (await outsider.get(card)).status_code == 404
        assert (await admin.get(card + "?page_size=A3")).status_code == 422
        for actor, size in [(admin, "A4"), (doctor, "A5")]:
            result = await actor.get(card + "?page_size=" + size)
            assert result.status_code == 200 and result.content.startswith(b"%PDF")
            assert "no-store" in result.headers["cache-control"]
        listing = base + "?encounter_type=OPD"
        department = base + "queue/" + visit["department"]
        await call(nurse, "GET", base + "assignable-doctors", status=403)
        for status in ("CHECKED_IN", "IN_PROGRESS"):
            if status == "IN_PROGRESS":
                await call(doctor, "POST", base + visit["id"] + "/start")
            row, = (await call(nurse, "GET", listing))["items"]
            assert row["id"] == visit["id"] and row["status"] == status
            assert row["doctor_id"] == assigned["id"]
            assert row["doctor_name"] == assigned["full_name"]
            assert "email" not in row and "doctor" not in row
            token, = await call(nurse, "GET", department)
            assert token["doctor_name"] == assigned["full_name"]
        assert (await call(outsider, "GET", listing))["items"] == []
        assert await call(outsider, "GET", department) == []


async def test_two_hospital_consultations_and_collections_without_abdm(monkeypatch):
    assert not get_settings().ABDM_ENABLED
    gateway_calls = []

    async def unavailable(*args, **kwargs):
        gateway_calls.append(True)
        raise AssertionError("Disabled integration attempted a gateway request")

    monkeypatch.setattr(ABDMClient, "_make_request", unavailable)
    monkeypatch.setattr(ABDMClient, "get_access_token", unavailable)
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin_a,
        AsyncClient(transport=transport, base_url="http://test") as admin_b,
        AsyncClient(transport=transport, base_url="http://test") as doctor_a,
        AsyncClient(transport=transport, base_url="http://test") as doctor_b,
    ):
        await tenant(admin_a)
        await tenant(admin_b)
        from io import BytesIO

        from PIL import Image

        banner = BytesIO()
        Image.new("RGB", (900, 155), "navy").save(banner, "PNG")
        assert (await admin_a.put("/api/v1/tenants/document-header", content=banner.getvalue(),
                                  headers={"Content-Type": "image/png"})).status_code == 200
        a = await invite(admin_a, doctor_a, "DOCTOR")
        b = await invite(admin_b, doctor_b, "DOCTOR")
        # Same synthetic demographics, service code and retry keys across hospitals.
        payload = {
            "request_id": str(uuid4()), "subjective": "Synthetic complaint", "objective": "Test exam",
            "assessment": "Test diagnosis", "plan": "Test plan", "icd_codes": ["J06.9"],
            "prescription": [{"drug_name": "Synthetic item", "dosage": "Test", "frequency": "1-0-1",
                              "duration_days": 3, "quantity": 6, "meal_timing": ["After Food"]}],
        }
        headers = {"Idempotency-Key": str(uuid4())}
        for admin, doctor, assigned, stranger, outsider, price in (
            (admin_a, doctor_a, a, admin_b, doctor_b, 125),
            (admin_b, doctor_b, b, admin_a, doctor_a, 220),
        ):
            await tariff(admin, "OPD:CONSULTATION", "OPD_CONSULT", price)
            patient, visit = await setup_visit(admin, assigned)
            eid = visit["id"]
            clinical = f"/api/v1/clinical/encounters/{eid}"
            await call(doctor, "POST", f"/api/v1/encounters/{eid}/start")
            await call(outsider, "GET", clinical + "/context", status=404)
            await call(outsider, "POST", clinical + "/complete", payload, 404)
            await call(admin, "POST", clinical + "/complete", payload, 403)
            completed = await call(doctor, "POST", clinical + "/complete", payload)
            assert completed["encounter"]["patient_id"] == patient["id"]
            assert await call(doctor, "POST", clinical + "/complete", payload) == completed
            pdf, = completed["prescription_pdf_urls"]
            rx = (await call(doctor, "GET", pdf)).content
            assert rx.startswith(b"%PDF") and (b"/Subtype /Image" in rx) == (admin is admin_a)
            await call(outsider, "GET", pdf, status=404)
            bill, = (await call(admin, "GET", BILLING + "/bills?patient_id=" + patient["id"]))["items"]
            line, = bill["items"]
            assert line["item_type"] == "CONSULTATION" and Decimal(line["unit_price"]) == price
            url = f"{BILLING}/bills/{bill['id']}"
            await call(stranger, "GET", url + "/ledger", status=404)
            payment = {"amount": str(price), "payment_method": "CASH"}
            denied = await stranger.post(url + "/payments", headers=headers, json=payment)
            assert denied.status_code == 404
            first = await admin.post(url + "/payments", headers=headers, json=payment)
            retry = await admin.post(url + "/payments", headers=headers, json=payment)
            assert first.status_code == retry.status_code == 201
            assert first.json()["id"] == retry.json()["id"]
            for suffix in ("/pdf", "/pdf?receipt_id=" + first.json()["id"]):
                document = (await call(admin, "GET", url + suffix)).content
                assert (b"/Subtype /Image" in document) == (admin is admin_a)
            ledger = await call(admin, "GET", url + "/ledger")
            assert ledger["bill"]["payment_status"] == "PAID"
            assert Decimal(ledger["bill"]["balance_due"]) == 0
            assert [entry["id"] for entry in ledger["payments"]] == [first.json()["id"]]
            # A changed draft must never look like a successful retry of the signed note.
            changed_rx = [{**payload["prescription"][0], "quantity": 9}]
            for change in ({"plan": "Changed plan"}, {"prescription": changed_rx}, {"request_id": str(uuid4())}):
                await call(doctor, "POST", clinical + "/complete", {**payload, **change}, 409)
            replay = await call(doctor, "POST", clinical + "/complete", dict(reversed(payload.items())))
            assert replay == completed
        for client in (admin_a, doctor_a, admin_b, doctor_b):
            await call(client, "POST", "/api/v1/auth/logout")
            await call(client, "GET", "/api/v1/auth/me", status=401)
        assert not gateway_calls


async def test_opd_waiting_day_boundary_and_isolation():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
        AsyncClient(transport=transport, base_url="http://test") as outsider,
    ):
        await tenant(admin)
        await tenant(outsider)
        assigned = await invite(admin, doctor, "DOCTOR")
        _, visit = await setup_visit(admin, assigned)
        base = "/api/v1/encounters/"
        day = (datetime.now(UTC) + timedelta(hours=5, minutes=30)).date()
        live = base + f"?encounter_type=OPD&target_date={day}"
        for viewer in (admin, doctor):
            row = next(r for r in (await call(viewer, "GET", live))["items"] if r["id"] == visit["id"])
            assert row["patient_name"] and row["uhid"].startswith("UHID-")
        assert not (await call(outsider, "GET", live))["items"]
        today = base + "?waiting_scope=today"
        earlier = base + "?waiting_scope=earlier"
        owner = await asyncpg.connect(OWNER)
        try:
            midnight = await owner.fetchval(
                "SELECT date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'"
            )

            for offset, included in [(-1, earlier), (0, today), (86400, None)]:
                await owner.execute("UPDATE encounters SET check_in_time=$1 WHERE id=$2",
                                    midnight + timedelta(seconds=offset), visit["id"])
                for path in (today, earlier):
                    result = await call(admin, "GET", path)
                    assert result["total"] == len(result["items"]) == int(path == included)
                    assert (await call(outsider, "GET", path))["total"] == 0
                assert (await call(admin, "GET", base))["items"][0]["status"] == "CHECKED_IN"
            await owner.execute("UPDATE encounters SET check_in_time=now() WHERE id=$1", visit["id"])
            await call(doctor, "POST", base + visit["id"] + "/start")
            assert (await call(admin, "GET", today))["total"] == 0
            await owner.execute("UPDATE encounters SET check_in_time=$1 WHERE id=$2",
                                midnight - timedelta(seconds=1), visit["id"])
            assert (await call(admin, "GET", earlier))["total"] == 0
            assert (await call(admin, "GET", base))["items"][0]["status"] == "IN_PROGRESS"
            await call(admin, "GET", base + "?waiting_scope=invalid", status=422)
        finally:
            await owner.close()


async def test_hospital_document_header():
    from io import BytesIO

    from PIL import Image

    transport = ASGITransport(app=app)
    url = "/api/v1/tenants/document-header"
    buf = BytesIO()
    Image.new("RGB", (800, 140), "navy").save(buf, "JPEG")
    headers = {"Content-Type": "image/jpeg"}
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as outsider,
    ):
        await tenant(admin)
        await tenant(outsider)
        assert (await call(admin, "GET", url))["image"] is None
        saved = await admin.put(url, content=buf.getvalue(), headers=headers)
        assert saved.status_code == 200 and saved.json()["image"].startswith("data:image/png;base64,")
        assert (await call(outsider, "GET", url))["image"] is None
        assert (await admin.put(url, content=b"bad", headers=headers)).status_code == 422
        assert (await call(admin, "GET", url)) == saved.json()
        for role in ("FRONT_DESK", "BILLING_CLERK", "DOCTOR"):
            async with AsyncClient(transport=transport, base_url="http://test") as member:
                await invite(admin, member, role)
                assert await call(member, "GET", url) == saved.json()
                expected = 403 if role == "DOCTOR" else 200
                assert (await member.put(url, content=buf.getvalue(), headers=headers)).status_code == expected
                if expected == 403:
                    await call(member, "DELETE", url, status=403)
        await call(admin, "DELETE", url)
        assert (await call(admin, "GET", url))["image"] is None


async def test_front_desk_concurrent_counter_check_in():
    import asyncio

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
        AsyncClient(transport=transport, base_url="http://test") as desk,
    ):
        await tenant(admin)
        assigned = await invite(admin, doctor, "DOCTOR")
        await invite(admin, desk, "FRONT_DESK")
        patient = await call(desk, "POST", "/api/v1/patients/", {
            "first_name": "Synthetic", "last_name": "Counter", "gender": "MALE",
            "date_of_birth": "1990-01-01", "phone": "9990001133",
            "state": "Maharashtra", "district": "Mumbai", "privacy_consent": True,
        }, 201)
        path = "/api/v1/encounters/"
        doctors = await call(desk, "GET", path + "assignable-doctors")
        selected = next(d for d in doctors if d["id"] == assigned["id"])
        data = {"patient_id": patient["id"], "doctor_id": selected["id"], "counter_walk_in": True,
                "encounter_type": "OPD", "department": selected["department"]}
        results = await asyncio.gather(desk.post(path, json=data), admin.post(path, json=data))
        assert sorted(r.status_code for r in results) == [201, 409]
        visit, = await call(desk, "GET", path + "counter/" + patient["id"] + "/today")
        assert visit["token_number"] and visit["status"] == "CHECKED_IN"
        assert (await desk.get(path + visit["id"] + "/opd-card.pdf")).status_code == 200
