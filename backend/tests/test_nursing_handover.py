import asyncio

import pytest
from app.main import app
from httpx import ASGITransport, AsyncClient

from tests.test_billing_workflow import OWNER, call, invite, setup_visit, tenant


@pytest.mark.skipif(not OWNER, reason="Needs isolated PostgreSQL and Redis")
async def test_nursing_handover():
    def client():
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async with client() as admin, client() as doctor, client() as nurse, client() as other, client() as second:
        await tenant(admin)
        assigned = await invite(admin, doctor, "DOCTOR")
        await invite(admin, other, "DOCTOR")
        await invite(admin, nurse, "NURSE")
        patient, visit = await setup_visit(admin, assigned)
        await tenant(second)
        await invite(second, second, "NURSE")
        queue = "/api/v1/clinical/triage"
        path = "/api/v1/clinical/encounters/" + visit["id"]
        url = path + "/handover"
        payload = {"doctor_id": assigned["id"], "patient_id": patient["id"],
                   "vitals": {"pulse": 70, "weight": 65, "height": 170}, "observation": "Synthetic check"}
        assert not (await call(nurse, "GET", queue))[0]["ready"]
        assert await call(other, "GET", queue) == []
        assert await call(second, "GET", queue) == []
        await call(second, "POST", url, payload, 404)
        await call(doctor, "POST", url, payload, 403)
        await call(nurse, "POST", url, {**payload, "vitals": {}}, 422)
        await call(nurse, "POST", url, {**payload, "doctor_id": patient["id"]}, 409)
        responses = await asyncio.gather(nurse.post(url, json=payload), nurse.post(url, json=payload))
        assert sorted(r.status_code for r in responses) == [201, 409]
        before = (await call(doctor, "GET", queue))[0]
        assert before["ready"] and before["handover_at"]
        await call(other, "GET", path + "/vitals-history", status=403)
        await call(second, "GET", path + "/vitals-history", status=404)
        history = await call(doctor, "GET", path + "/vitals-history")
        assert len(history) == 1 and history[0]["vitals"]["bmi"] == 22.5
        start = "/api/v1/encounters/" + visit["id"] + "/start"
        await call(nurse, "POST", start, status=403)
        result = await call(doctor, "POST", start)
        after = (await call(doctor, "GET", queue))[0]
        assert after["handover_at"] == before["handover_at"] and after["started_at"]
        assert after["patient_id"] == patient["id"] and after["uhid"] == before["uhid"]
        assert await call(other, "GET", queue) == []
        assert result["latest_note"] is None
        assert result["nursing_handover"]["objective"] == "Synthetic check"
        assert result["nursing_handover"]["vitals"]["pulse"] == 70
        await call(nurse, "POST", url, payload, 409)
        assert await call(nurse, "GET", queue) == []
