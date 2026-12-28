import asyncpg
import pytest
from app.main import app
from httpx import ASGITransport, AsyncClient

from .test_billing_workflow import OWNER, call, invite, setup_visit, tenant

pytestmark = pytest.mark.skipif(not OWNER, reason="Isolated PostgreSQL only")
ROOT = "/api/v1/encounters/"


async def age_visit(client, visit):
    conn = await asyncpg.connect(OWNER)
    try:
        await conn.execute("UPDATE encounters SET check_in_time=now()-interval '2 days' WHERE id=$1", visit["id"])
    finally:
        await conn.close()
    rows = await call(client, "GET", ROOT + "?waiting_scope=earlier")
    item = next(row for row in rows["items"] if row["id"] == visit["id"])
    assert item["patient_name"] and item["uhid"]
    return item["check_in_time"]


async def test_prior_token_access_and_replay():
    def client():
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async with client() as admin, client() as worker, client() as desk, client() as other:
        from app.core.security import security_redis

        uid = await tenant(admin)
        cache = await security_redis()
        key = f"auth:session:{uid}"
        await cache.expire(key, 180)
        await call(admin, "GET", ROOT + "?waiting_scope=today&queue_poll=1")
        assert 0 < await cache.ttl(key) <= 180
        await call(admin, "GET", ROOT + "?waiting_scope=today")
        assert await cache.ttl(key) > 180
        await tenant(other)
        doctor = await invite(admin, worker, "DOCTOR")
        await invite(admin, desk, "FRONT_DESK")
        for action, reason in [("NO_SHOW", "NOT_PRESENT"), ("CANCELLED", "PATIENT_REQUEST"),
                               ("REISSUE", "RETURNED_FOR_VISIT")]:
            patient, visit = await setup_visit(admin, doctor)
            url = ROOT + visit["id"] + "/resolve-token"
            data = {"action": action, "reason": reason, "patient_id": patient["id"],
                        "token_number": visit["token_number"], "arrival": visit["check_in_time"]}
            await call(desk, "POST", url, data, 409)
            data["arrival"] = await age_visit(desk, visit)
            await call(desk, "POST", url, dict(data, reason=""), 422)
            await call(worker, "POST", url, data, 403)
            await call(other, "POST", url, data, 404)
            result = await call(desk, "POST", url, data)
            assert result["action"] == action
            if action == "REISSUE":
                assert result["token_number"] != visit["token_number"]
                assert (await call(desk, "GET", ROOT + "?waiting_scope=today"))["total"] == 1
            else:
                assert result["status"] == "CANCELLED"
            await call(desk, "POST", url, data, 409)
            assert (await call(desk, "GET", ROOT + "?waiting_scope=earlier"))["total"] == 0


@pytest.mark.parametrize("paid", [True, False])
async def test_prior_appointment_billing_guard(monkeypatch, paid):
    from datetime import datetime, time
    from importlib import import_module

    from .test_appointments import (
        APPT,
        OPD_TIMEZONE,
        booking,
        setup_doctor,
        start,
        synthetic_patient,
    )

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as worker,
        AsyncClient(transport=transport, base_url="https://test") as desk,
    ):
        await tenant(admin)
        await invite(admin, desk, "FRONT_DESK")
        doctor, department, _, day = await setup_doctor(admin, worker)

        class HospitalClock(datetime):
            @classmethod
            def now(cls, tz=None):
                current = datetime.combine(day, time(9, 30), OPD_TIMEZONE)
                return current.astimezone(tz) if tz else current.replace(tzinfo=None)

        for service in ("appointment_service", "encounter_service", "token_resolution"):
            monkeypatch.setattr(import_module("app.services." + service), "datetime", HospitalClock)
        payload = booking(doctor, department, start(day, 10, 0), patient=synthetic_patient)
        if paid:
            payload.update(payment_method="CASH", tender="500.00")
        book = await call(admin, "POST", APPT + "/", payload, 201)
        await call(admin, "POST", APPT + "/" + book["id"] + "/check-in")
        visit = (await call(admin, "GET", ROOT + "?waiting_scope=today"))["items"][0]
        url = ROOT + visit["id"] + "/resolve-token"
        data = {"action": "NO_SHOW", "reason": "NOT_PRESENT", "patient_id": visit["patient_id"],
                "arrival": await age_visit(admin, visit), "token_number": visit["token_number"]}
        await call(desk, "POST", url, data, 403)
        await call(admin, "POST", url, data, 409 if paid else 200)
        if paid:
            data.update(action="REISSUE", reason="RETURNED_FOR_VISIT")
            await call(desk, "POST", url, data)
        conn = await asyncpg.connect(OWNER)
        try:
            row = await conn.fetchrow("""
                SELECT a.status,b.payment_status,b.id FROM appointments a JOIN bills b
                ON b.encounter_id=a.encounter_id WHERE a.id=$1
            """, book["id"])
            assert await conn.fetchval("""
                SELECT count(*) FROM audit_logs WHERE entity_id::text=$1 AND new_value->>'reason'=$2
            """, visit["id"], data["reason"]) == 1
            assert str(row["id"]) == book["bill_id"]
            assert row["status"] == ("CHECKED_IN" if paid else "NO_SHOW")
            assert row["payment_status"] == ("PAID" if paid else "CANCELLED")
            assert await conn.fetchval("SELECT count(*) FROM bills WHERE encounter_id=$1", visit["id"]) == 1
        finally:
            await conn.close()
