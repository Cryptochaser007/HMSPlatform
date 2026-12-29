"""Appointment workflows through the HTTP API with the restricted PostgreSQL role."""

import asyncio
from datetime import datetime, time, timedelta
from decimal import Decimal
from importlib import import_module
from uuid import uuid4

import asyncpg
import pytest
from app.core.wasa_security import mask_pii_dict
from app.main import app
from app.services.encounter_service import OPD_TIMEZONE
from httpx import ASGITransport, AsyncClient

from .test_billing_workflow import BILLING, DEPARTMENT, OWNER, call, invite, tariff, tenant

APPT = "/api/v1/appointments"
pytestmark = pytest.mark.skipif(not OWNER, reason="Requires the isolated appointment test database")
synthetic_patient = {
    "first_name": "Synthetic", "last_name": "Appointment", "gender": "FEMALE", "phone": "9876501234",
    "secondary_number": "9876504321", "age": 40, "state": "Maharashtra", "district": "Mumbai",
    "address_line1": "Synthetic Address", "privacy_consent": True,
}


async def setup_doctor(admin, worker, *, capacity=1):
    doctor = await invite(admin, worker, "DOCTOR")
    doctor_id = doctor["id"]
    data = await call(admin, "GET", APPT + "/settings")
    # Tenant registration permits selection of specialties; the starter tenant may only have OPD.
    department = next((item for item in data["departments"] if item["name"] == DEPARTMENT), None)
    if not department:
        admin_id = (await call(admin, "GET", "/api/v1/auth/me"))["id"]
        connection = await asyncpg.connect(OWNER)
        try:
            department = {"id": str(await connection.fetchval("""
                INSERT INTO departments(hospital_id,name) SELECT hospital_id,$2 FROM users WHERE id=$1
                RETURNING id
            """, admin_id, DEPARTMENT))}
        finally:
            await connection.close()
    base = await tariff(admin, "APPT:CONSULT", "OPD_CONSULT", "225.25", gst=5)
    followup = await tariff(admin, "APPT:FOLLOWUP", "OPD_CONSULT", "100.00")
    await call(admin, "PUT", APPT + "/departments/" + department["id"], {
        "is_appointment_applicable": True, "is_active": True,
    })
    await call(admin, "PUT", APPT + f"/doctors/{doctor_id}/eligibility", {
        "is_appointment_applicable": True, "tariff_id": base["id"], "followup_tariff_id": followup["id"],
    })
    day = datetime.now(OPD_TIMEZONE).date() + timedelta(days=2)
    await call(admin, "POST", APPT + f"/doctors/{doctor_id}/schedules", {
        "day_of_week": day.weekday(), "start_time": "10:00", "end_time": "11:00",
        "slot_duration_minutes": 15, "max_patients_per_slot": capacity,
    })
    return doctor_id, department["id"], base["id"], day


def start(day, hour, minute):
    return datetime.combine(day, time(hour, minute), OPD_TIMEZONE).isoformat()


def booking(doctor, department, when, **values):
    return {"request_id": str(uuid4()), "doctor_id": doctor, "department_id": department, "slot_start": when, **values}


async def test_appointment_eligibility_enforces_all_four_rules_and_tenant_boundary():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as worker,
        AsyncClient(transport=transport, base_url="https://test") as outsider,
    ):
        await tenant(admin)
        await tenant(outsider)
        doctor, department, fee, day = await setup_doctor(admin, worker)
        endpoint = APPT + "/eligible-doctors"
        assert [item["id"] for item in await call(admin, "GET", endpoint)] == [doctor]
        assert await call(outsider, "GET", endpoint) == []
        await call(outsider, "GET", APPT + f"/doctors/{doctor}/slots?date={day}", status=404)
        await call(worker, "GET", APPT + "/settings", status=403)

        owner = await asyncpg.connect(OWNER)
        try:
            for change, restore, identifier in (
                ("UPDATE users SET is_active=false WHERE id=$1", "UPDATE users SET is_active=true WHERE id=$1", doctor),
                ("UPDATE users SET is_deleted=true WHERE id=$1", "UPDATE users SET is_deleted=false WHERE id=$1", doctor),
                ("UPDATE users SET is_appointment_applicable=false WHERE id=$1",
                 "UPDATE users SET is_appointment_applicable=true WHERE id=$1", doctor),
                ("UPDATE departments SET is_appointment_applicable=false WHERE id=$1",
                 "UPDATE departments SET is_appointment_applicable=true WHERE id=$1", department),
                ("UPDATE service_tariffs SET is_active=false WHERE id=$1",
                 "UPDATE service_tariffs SET is_active=true WHERE id=$1", fee),
            ):
                await owner.execute(change, identifier)
                assert await call(admin, "GET", endpoint) == []
                await owner.execute(restore, identifier)
            await owner.execute("DELETE FROM doctor_service_items WHERE doctor_id=$1", doctor)
            assert await call(admin, "GET", endpoint) == []
        finally:
            await owner.close()


async def test_appointment_slots_concurrent_capacity_reschedule_and_cancel():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as worker,
        AsyncClient(transport=transport, base_url="https://test") as other,
    ):
        await tenant(admin)
        await tenant(other)
        doctor, department, _, day = await setup_doctor(admin, worker, capacity=2)
        endpoint = APPT + f"/doctors/{doctor}/slots?date={day}"
        await call(admin, "POST", APPT + f"/doctors/{doctor}/leaves", {
            "starts_at": start(day, 10, 16), "ends_at": start(day, 10, 20),
        }, 201)
        slots = (await call(admin, "GET", endpoint))["slots"]
        assert [slot["status"] for slot in slots] == ["AVAILABLE", "BLOCKED", "AVAILABLE", "AVAILABLE"]
        assert slots[0]["remaining_capacity"] == 2
        when = start(day, 10, 0)
        data = [booking(doctor, department, when, patient={
            **synthetic_patient, "phone": "98765012" + str(number), "last_name": "Concurrency",
        }) for number in range(10, 13)]
        results = await asyncio.gather(*(admin.post(APPT + "/", json=value) for value in data))
        assert sorted(response.status_code for response in results) == [201, 201, 409], [r.text for r in results]
        first_response = next(result for result in results if result.status_code == 201)
        first = first_response.json()
        winner = data[results.index(first_response)]
        retried = await call(admin, "POST", APPT + "/", winner, 201)
        assert retried["id"] == first["id"]
        assert (await call(admin, "GET", endpoint))["slots"][0]["status"] == "BOOKED"
        duplicate = await call(admin, "POST", APPT + "/search", {"query": "Concurrency"})
        assert len(duplicate["items"]) == 2 and duplicate["counts"]["BOOKED"] == 2
        losing_input = data[next(index for index, result in enumerate(results) if result.status_code == 409)]
        losing_phone = losing_input["patient"]["phone"]
        assert (await call(admin, "POST", "/api/v1/patients/search", {"query": losing_phone}))["total"] == 0
        assert (await call(other, "GET", APPT + "/"))["items"] == []
        await call(other, "POST", APPT + "/" + first["id"] + "/cancel", status=404)
        rescheduled = await call(admin, "POST", APPT + "/" + first["id"] + "/reschedule", {
            "slot_start": start(day, 10, 30),
        })
        assert rescheduled["bill_id"] == first["bill_id"]
        assert (await call(admin, "GET", endpoint))["slots"][0]["remaining_capacity"] == 1
        await call(admin, "POST", APPT + "/", booking(
            doctor, department, start(day, 10, 30), patient_id=first["patient_id"]), 409)
        cancel_url = APPT + "/" + first["id"] + "/cancel"
        await call(admin, "POST", cancel_url, {"reason": "INVALID"}, 422)
        cancelled = await call(admin, "POST", cancel_url, {"reason": "PATIENT_REQUEST"})
        assert Decimal(str(cancelled["balance_due"])) == 0
        assert cancelled["status"] == "CANCELLED"
        assert cancelled["payment_status"] == "CANCELLED"
        assert (await call(admin, "GET", endpoint))["slots"][2]["remaining_capacity"] == 2
        await call(admin, "POST", APPT + "/" + first["id"] + "/cancel")


async def test_check_in_ledger_cash_change_free_followup_and_encrypted_registration(monkeypatch):
    booking_module = import_module("app.services.appointment_service")
    encounter_module = import_module("app.services.encounter_service")

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as worker,
    ):
        admin_id = await tenant(admin)
        doctor, department, _, day = await setup_doctor(admin, worker)

        class HospitalClock(datetime):
            @classmethod
            def now(cls, tz=None):
                current = datetime.combine(day, time(9, 30), OPD_TIMEZONE)
                return current.astimezone(tz) if tz else current.replace(tzinfo=None)

        monkeypatch.setattr(booking_module, "datetime", HospitalClock)
        monkeypatch.setattr(encounter_module, "datetime", HospitalClock)
        payload = booking(doctor, department, start(day, 10, 0), patient=synthetic_patient,
                          discount_amount="25.25", payment_method="CASH", tender="250.00",
                          remarks="Synthetic private remark")
        visit = await call(admin, "POST", APPT + "/", payload, 201)
        identifier = visit["id"]
        assert visit["status"] == "BOOKED"
        assert visit["token_number"] is None
        assert Decimal(str(visit["total_amount"])) == Decimal("210.00")
        assert visit["payment_status"] == "PAID"
        assert Decimal(str(visit["cash_change"])) == Decimal("40.00")
        invoice = await call(admin, "GET", BILLING + f"/bills/{visit['bill_id']}/pdf")
        assert invoice.content.startswith(b"%PDF")
        shortcut = "/api/v1/encounters/" + visit["encounter_id"]
        await call(admin, "PUT", shortcut, {"status": "CHECKED_IN"}, 409)
        checked = await asyncio.gather(*(call(admin, "POST", APPT + f"/{identifier}/check-in") for _ in range(2)))
        assert checked[0]["token_number"] and checked[0]["token_number"] == checked[1]["token_number"]
        assert checked[0]["status"] == "CHECKED_IN"
        encounter = await call(admin, "GET", shortcut)
        assert encounter["token_number"] == checked[0]["token_number"]
        await call(admin, "POST", shortcut + "/start")
        await call(admin, "POST", shortcut + "/complete")
        statuses = await call(admin, "GET", APPT + "/?status=COMPLETED")
        assert [v["id"] for v in statuses["items"]] == [identifier]
        await call(admin, "PUT", APPT + "/settings", {
            "appointment_followup_days": 7, "appointment_free_followup": True,
        })
        preview = await call(admin, "GET", APPT + "/follow-up"
                             + f"?patient_id={visit['patient_id']}&doctor_id={doctor}&visit_date={day}")
        assert preview["eligible"] and preview["free"] and preview["expires_on"]
        query = APPT + f"/follow-up?patient_id={visit['patient_id']}&doctor_id={doctor}&visit_date="
        assert (await call(admin, "GET", query + preview["expires_on"]))["eligible"]
        after = datetime.fromisoformat(preview["expires_on"]).date() + timedelta(days=1)
        assert not (await call(admin, "GET", query + str(after)))["eligible"]
        await call(admin, "PUT", APPT + "/settings", {
            "appointment_followup_days": 7, "appointment_free_followup": False,
        })
        paid = await call(admin, "GET", query + str(day))
        assert paid["eligible"] and not paid["free"] and Decimal(str(paid["tariff"]["unit_price"])) == 100
        await call(admin, "POST", APPT + "/", booking(
            doctor, department, start(day, 10, 15), patient_id=visit["patient_id"], preview_key=preview["preview_key"],
        ), 409)
        await call(admin, "PUT", APPT + "/settings", {
            "appointment_followup_days": 7, "appointment_free_followup": True,
        })
        followup = await call(admin, "POST", APPT + "/", booking(
            doctor, department, start(day, 10, 15), patient_id=visit["patient_id"], preview_key=preview["preview_key"],
        ), 201)
        assert followup["followup_eligible"] and followup["free_visit"]
        assert followup["visit_type"] == "FOLLOW_UP"
        assert Decimal(followup["total_amount"]) == 0 and followup["payment_status"] == "PAID"
        repeat = await call(admin, "POST", APPT + "/", payload, 201)
        assert repeat["cash_change"] == visit["cash_change"]

        owner = await asyncpg.connect(OWNER)
        try:
            hospital = await owner.fetchval("SELECT hospital_id FROM users WHERE id=$1", admin_id)
            assert await owner.fetchval(
                "SELECT count(*) FROM bill_items WHERE hospital_id=$1 AND reference_id=$2", hospital, visit["encounter_id"],
            ) == 1
            totals = await owner.fetchrow("SELECT discount_amount,tax_amount FROM bills WHERE id=$1", visit["bill_id"])
            assert (totals["discount_amount"], totals["tax_amount"]) == (Decimal("25.25"), Decimal("10.00"))
            assert await owner.fetchval(
                "SELECT count(*) FROM consents WHERE hospital_id=$1 AND patient_id=$2", hospital, visit["patient_id"],
            ) == 1
            encrypted = await owner.fetchval("SELECT secondary_number FROM patients WHERE id=$1", visit["patient_id"])
            remarks = await owner.fetchval("SELECT remarks FROM appointments WHERE id=$1", identifier)
            assert encrypted.startswith("v1:") and "9876504321" not in encrypted
            assert remarks.startswith("v1:") and "Synthetic private remark" not in remarks
            assert await owner.fetchval(
                "SELECT count(*) FROM audit_logs WHERE hospital_id=$1 AND entity_type='Appointment' AND entity_id=$2",
                hospital, identifier,
            ) == 2
        finally:
            await owner.close()

async def test_private_online_request_and_encrypted_external_referrer():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as clinician,
        AsyncClient(transport=transport, base_url="https://test") as patient,
        AsyncClient(transport=transport, base_url="https://test") as outsider,
    ):
        await tenant(admin)
        await tenant(outsider)
        doctor, department, _, day = await setup_doctor(admin, clinician)
        registered = await call(admin, "POST", "/api/v1/patients/", synthetic_patient, 201)
        referrer = await call(admin, "POST", APPT + "/referrers", {
            "name": "Synthetic referrer", "contact": "9876509876",
        }, 201)
        assert (await call(admin, "GET", APPT + "/referrers"))["external"] == [referrer]
        assert (await call(outsider, "GET", APPT + "/referrers"))["external"] == []
        invitation = (await call(admin, "POST", APPT + "/invitations", {"patient_id": registered["id"]}, 201))["invitation"]
        assert mask_pii_dict({"invitation": invitation, "request_note": "Private", "secondary_number": "9876504321"}) == {
            "invitation": "[REDACTED]", "request_note": "[REDACTED]", "secondary_number": "XXXXXX4321",
        }
        await call(patient, "GET", APPT + "/", status=401)
        await call(patient, "POST", APPT + "/online-requests", {
            "invitation": "invalid-appointment-link", "preferred_date": day.isoformat(),
        }, 401)
        online = {"invitation": invitation, "preferred_date": day.isoformat(), "remarks": "Morning preferred"}
        for _ in range(2):
            assert await call(patient, "POST", APPT + "/online-requests", online, 201) == {"accepted": True}
        pending = (await call(admin, "GET", APPT + "/?status=PENDING"))["items"]
        assert len(pending) == 1 and pending[0]["patient_id"] == registered["id"]
        assert pending[0]["request_note"] == "Morning preferred" and pending[0]["token_number"] is None
        assert (await call(outsider, "GET", APPT + "/?status=PENDING"))["items"] == []
        confirmed = await call(admin, "POST", APPT + "/", booking(
            doctor, department, start(day, 10, 0), pending_id=pending[0]["id"], external_referrer_id=referrer["id"],
        ), 201)
        assert confirmed["id"] == pending[0]["id"] and confirmed["visit_type"] == "ONLINE_BOOKING"
        assert confirmed["status"] == "BOOKED" and confirmed["bill_id"]
        await call(admin, "POST", APPT + f"/{confirmed['id']}/no-show", status=409)
        assert (await call(admin, "GET", APPT + "/?status=PENDING"))["items"] == []
        assert (await call(admin, "GET", APPT + "/?visits_only=true"))["items"] == []
        assert (await call(admin, "GET", APPT + "/filters"))["options"][0]["id"] == doctor

        owner = await asyncpg.connect(OWNER)
        try:
            stored = await owner.fetchrow("SELECT name,contact FROM external_referrers WHERE id=$1", referrer["id"])
            assert stored["name"].startswith("v1:") and stored["contact"].startswith("v1:")
        finally:
            await owner.close()



async def test_optional_cashier():
    def client():
        return AsyncClient(transport=ASGITransport(app=app), base_url="https://test")

    async with client() as admin, client() as doctor, client() as desk, client() as other:
        await tenant(admin)
        await tenant(other)
        doc, dept, _, day = await setup_doctor(admin, doctor)
        uid = (await invite(admin, desk, "FRONT_DESK"))["id"]
        grant = f"/api/v1/staff/{uid}/cashier"
        base = "/api/v1/cashier"
        flags = {"desk_collect": True, "desk_print": False}
        assert not (await call(desk, "GET", base + "/access"))["desk_collect"]
        await call(desk, "PUT", grant, flags, 403)
        await call(other, "PUT", grant, flags, 404)
        await call(admin, "PUT", f"/api/v1/staff/{doc}/cashier", flags, 404)
        data = booking(doc, dept, start(day, 10, 0), patient=synthetic_patient,
                       payment_method="CASH", tender="100")
        await call(desk, "POST", APPT + "/", data, 403)
        await call(admin, "PUT", grant, flags)
        visit = await call(desk, "POST", APPT + "/", data, 201)
        assert "balance_due" not in visit
        assert "balance_due" not in (await call(desk, "GET", APPT + "/"))["items"][0]
        query = {"uhid": visit["uhid"]}
        bill = (await call(desk, "POST", base + "/lookup", query))[0]
        assert Decimal(str(bill["due"])) > 0
        path = base + "/" + bill["id"]
        await call(desk, "POST", path + "/print", query, 403)
        pay = dict(query, payment_method="UPI", amount=bill["due"], payment_id=str(uuid4()))
        await call(desk, "POST", path + "/pay", dict(pay, uhid="unknown"), 404)
        await call(desk, "POST", path + "/pay", dict(pay, payment_method="INSURANCE"), 422)
        await call(desk, "POST", path + "/pay", dict(pay, amount="999.99"), 409)
        receipt = await call(desk, "POST", path + "/pay", pay, 201)
        assert await call(desk, "POST", path + "/pay", pay, 201) == receipt
        assert (await call(desk, "GET", base + "/access"))["today"]["receipts"] == 2
        await call(desk, "GET", BILLING + "/bills", status=403)
        await call(admin, "PUT", grant, {"desk_print": True, "desk_collect": False})
        await call(desk, "POST", path + "/pay", pay, 403)
        item = (await call(desk, "POST", base + "/lookup", query))[0]
        assert Decimal(str(item["due"])) == 0
        for suffix in ("", "?receipt_id=" + item["receipts"][0]["id"]):
            assert (await desk.post(path + "/print" + suffix, json=query)).content.startswith(b"%PDF-")
        await call(admin, "PUT", grant, {"desk_collect": False, "desk_print": False})
        await call(desk, "POST", path + "/print", query, 403)
        await call(desk, "POST", base + "/lookup", query, 403)

        account = f"/api/v1/staff/{uid}/account"
        await call(admin, "PUT", grant, flags)
        await call(admin, "PUT", account, {"action": "deactivate", "reason": "Leave"})
        await call(admin, "PUT", grant, flags, 409)
        await call(admin, "PUT", account, {"action": "reactivate"}, 422)
        review = {"action": "reactivate", "cashier_review": {"desk_collect": False, "desk_print": True}}
        await call(other, "PUT", account, review, 404)
        await call(admin, "PUT", account, review)
        await call(admin, "PUT", account, review, 409)
        member = next(r for r in await call(admin, "GET", "/api/v1/staff") if r["id"] == uid)
        assert member["is_active"] and member["desk_print"] and not member["desk_collect"]

        archive = {"action": "archive", "reason": "Resigned", "separation_date": "2025-01-20"}
        directory = await call(admin, "POST", "/api/v1/staff", {"full_name": "Test ward", "category": "OTHER"}, 201)
        for person in (uid, directory["id"]):
            root = f"/api/v1/staff/{person}"
            route = root + "/employment"
            await call(other, "PUT", route, archive, 404)
            await call(admin, "PUT", route, dict(archive, separation_date="2999-01-01"), 422)
            await call(admin, "PUT", route, archive)
            await call(admin, "PUT", route, archive, 409)
            await call(admin, "PUT", root, {"full_name": "Changed"}, 409)
            if person == uid:
                await call(admin, "PUT", account, review, 409)
                await call(admin, "PUT", grant, flags, 409)
            await call(admin, "PUT", route, {"action": "restore"})
            await call(admin, "PUT", route, {"action": "restore"}, 409)
            restored = next(r for r in await call(admin, "GET", "/api/v1/staff") if r["id"] == person)
            assert not restored["archived_at"]
            if person == uid:
                assert not restored["is_active"] and not restored["desk_print"]
