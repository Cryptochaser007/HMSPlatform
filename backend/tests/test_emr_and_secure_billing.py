"""Exercise consultation and collections against disposable PostgreSQL and Redis."""

import asyncio
import os
import re
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import asyncpg
import pytest
from app.main import app
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

from tests.test_billing_workflow import (
    BILLING,
    OWNER,
    call,
    invite,
    lab_catalog,
    setup_visit,
    tariff,
    tenant,
)

pytestmark = pytest.mark.skipif(not OWNER, reason="Requires the isolated PostgreSQL and Redis environment")
ROOT = "/api/v1"


@pytest.mark.parametrize("partial", [False, True])
async def test_optional_soap_and_icd_signing(partial):
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
    ):
        await tenant(admin)
        assigned = await invite(admin, doctor, "DOCTOR")
        _, visit = await setup_visit(admin, assigned)
        eid = visit["id"]
        await call(doctor, "POST", f"{ROOT}/encounters/{eid}/start")
        url = f"{ROOT}/clinical/encounters/{eid}/complete"
        payload = {"request_id": str(uuid4()), "subjective": "  ", "objective": None}
        await call(doctor, "POST", url, {**payload, "icd_codes": ["invalid"]}, 422)
        if partial:
            payload.update(assessment="  Synthetic diagnosis  ", icd_codes=["E11.9"])
        result = await call(doctor, "POST", url, payload)
        note = result["note"]
        assert note["finalized_at"] and result["encounter"]["status"] == "COMPLETED"
        assert note["subjective"] is note["objective"] is note["plan"] is None
        assert note["assessment"] == ("Synthetic diagnosis" if partial else None)
        assert note["icd_codes"] == (["E11.9"] if partial else [])
        assert await call(doctor, "POST", url, payload) == result


async def test_complete_consultation_is_atomic_signed_and_replay_safe():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
        AsyncClient(transport=transport, base_url="http://test") as other_doctor,
        AsyncClient(transport=transport, base_url="http://test") as tech,
        AsyncClient(transport=transport, base_url="http://test") as radiologist,
    ):
        await tenant(admin)
        assigned = await invite(admin, doctor, "DOCTOR")
        await invite(admin, other_doctor, "DOCTOR")
        await invite(admin, tech, "LAB_TECHNICIAN")
        await invite(admin, radiologist, "RADIOLOGIST")
        patient, visit = await setup_visit(admin, assigned)
        rate_url = BILLING + "/consultation-rate"
        rate = await call(admin, "PUT", rate_url, {
            "doctor_id": assigned["id"], "unit_price": "210", "gst_percentage": "0",
        })
        assert rate["effective_scope"] == "DOCTOR"
        test = await lab_catalog(tech)
        eid = visit["id"]
        context = f"{ROOT}/clinical/encounters/{eid}"
        owner = await asyncpg.connect(OWNER)
        try:
            await owner.execute("UPDATE encounters SET check_in_time=now()-interval '2 hours' WHERE id=$1", eid)
        finally:
            await owner.close()
        await call(other_doctor, "POST", f"{ROOT}/encounters/{eid}/start", status=403)
        started = await call(doctor, "POST", f"{ROOT}/encounters/{eid}/start")
        assert started["status"] == "IN_PROGRESS" and started["start_time"]
        assert started["opd_tat_breached"] and started["opd_wait_minutes"] >= 120
        assert started["patient"]["registration_number"] == patient["registration_number"]
        assert "phone" not in started["patient"]
        await call(doctor, "POST", f"{ROOT}/encounters/{eid}/complete", status=409)
        followup = (date.today() + timedelta(days=7)).isoformat()
        payload = {
            "request_id": str(uuid4()), "subjective": "Synthetic complaint", "objective": "Synthetic exam",
            "assessment": "Synthetic diagnosis", "plan": "Follow up", "icd_codes": ["J06.9"],
            "vitals": {"pulse": 72, "height": 170, "weight": 65},
            "follow_up_date": followup, "prescription": [{
                "drug_name": "Synthetic medicine", "dosage": "Test", "frequency": "1-0-1",
                "duration_days": 3, "quantity": 6, "meal_timing": ["After Food"],
            }],
            "labs": [{"test_id": str(uuid4())}],
            "radiology": [{"modality": "XRAY", "body_part": "Synthetic body part"}],
        }
        await call(doctor, "POST", context + "/complete", payload, 404)
        assert (await call(doctor, "GET", context + "/context"))["status"] == "IN_PROGRESS"
        assert (await call(doctor, "GET", f"{ROOT}/clinical/notes/{eid}")) == []
        assert (await call(doctor, "GET", f"{ROOT}/clinical/prescriptions/{eid}")) == []
        payload["labs"] = [{"test_id": test["id"]}]
        completed = await call(doctor, "POST", context + "/complete", payload)
        assert completed["encounter"]["status"] == "COMPLETED"
        assert completed["encounter"]["end_time"] and completed["encounter"]["follow_up_date"] == followup
        note = completed["note"]
        assert note["finalized_at"] and re.fullmatch("[0-9a-f]{64}", note["digital_signature"])
        assert note["vitals"]["bmi"] == 22.5
        assert completed["prescriptions"][0]["status"] == "SIGNED"
        assert (await call(doctor, "GET", completed["prescription_pdf_urls"][0])).content.startswith(b"%PDF")
        assert await call(doctor, "POST", context + "/complete", payload) == completed
        assert len(completed["lab_order_ids"]) == len(completed["radiology_order_ids"]) == 1
        bills = await call(admin, "GET", BILLING + "/bills?patient_id=" + patient["id"])
        assert {item["item_type"] for bill in bills["items"] for item in bill["items"]} == {
            "CONSULTATION", "LAB_TEST", "RADIOLOGY",
        }
        consultations = [
            item for bill in bills["items"] for item in bill["items"] if item["item_type"] == "CONSULTATION"
        ]
        assert len(consultations) == 1 and Decimal(consultations[0]["unit_price"]) == 210
        assert not consultations[0]["ipd_unpriced"]
        order = completed["lab_order_ids"][0]
        await call(tech, "PUT", f"{ROOT}/lab/orders/{order}/collect")
        await call(tech, "POST", f"{ROOT}/lab/results", {
            "order_id": order, "results": [{"parameter_name": "Synthetic test", "value": "77", "reference_range": "1-2"}],
        })
        assert (await call(doctor, "GET", context + "/history"))["labs"][0]["results"] == []
        await call(tech, "PUT", f"{ROOT}/lab/orders/{order}/verify", {})
        result = (await call(doctor, "GET", context + "/history"))["labs"][0]["results"][0]
        assert result["is_abnormal"] and result["flag"] == "CRITICAL" and result["verified_at"]
        report = await call(radiologist, "POST", f"{ROOT}/radiology/reports", {
            "order_id": completed["radiology_order_ids"][0], "findings": "Synthetic findings",
            "impression": "Synthetic impression", "is_critical": True,
        }, 201)
        assert (await call(doctor, "GET", context + "/history"))["radiology"][0]["report"] is None
        await call(radiologist, "PUT", f"{ROOT}/radiology/reports/{report['id']}/verify")
        verified = (await call(doctor, "GET", context + "/history"))["radiology"][0]["report"]
        assert verified["impression"] == "Synthetic impression" and verified["is_critical"]
        await call(doctor, "GET", context + "/whatsapp-link", status=404)

        owner = await asyncpg.connect(OWNER)
        try:
            with pytest.raises(asyncpg.CheckViolationError, match="Finalized notes are immutable"):
                await owner.execute("UPDATE clinical_notes SET plan='overwritten' WHERE id=$1", note["id"])
            await owner.execute("UPDATE lab_orders SET created_at=now()-interval '48 hours' WHERE id=$1", order)
            await owner.execute("""
                UPDATE patients SET notifications_enabled=true,notification_channels='["WHATSAPP"]'::jsonb
                WHERE id=$1
            """, patient["id"])
        finally:
            await owner.close()
        assert (await call(doctor, "GET", context + "/history"))["labs"][0]["tat_breached"]
        link = (await call(doctor, "GET", context + "/whatsapp-link"))["url"]
        assert link.startswith("https://wa.me/919990001100?") and patient["registration_number"] not in link
        amendment = await call(doctor, "PUT", f"{ROOT}/clinical/notes/{note['id']}/amend", {"plan": "Corrected plan"})
        assert amendment["is_amendment"] and amendment["amended_from_id"] == note["id"]
        assert amendment["digital_signature"] != note["digital_signature"]


async def test_guided_walk_in_rate_precedence_and_tenant_boundary():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
        AsyncClient(transport=transport, base_url="http://test") as external_admin,
    ):
        await tenant(admin)
        await tenant(external_admin)
        assigned = await invite(admin, doctor, "DOCTOR")
        url = BILLING + "/consultation-rate"
        selected = f"{url}?doctor_id={assigned['id']}"
        await call(external_admin, "GET", selected, status=404)
        await call(doctor, "GET", selected, status=403)
        await call(external_admin, "PUT", url, {
            "doctor_id": assigned["id"], "unit_price": "1", "gst_percentage": "0",
        }, 404)
        assert await call(admin, "GET", selected) == {
            "configured": None, "effective": None, "effective_scope": None,
        }
        default = await call(admin, "PUT", url, {"unit_price": "100", "gst_percentage": "0"})
        assert default["effective"]["service_code"] == "OPD:CONSULTATION"
        rates = await call(admin, "GET", selected)
        assert rates["configured"] is None and rates["effective_scope"] == "HOSPITAL"
        await tariff(admin, f"OPD:DEPARTMENT:{assigned['department'].upper()}", "OPD_CONSULT", 150)
        rates = await call(admin, "GET", selected)
        assert rates["effective_scope"] == "DEPARTMENT" and Decimal(rates["effective"]["unit_price"]) == 150
        draft = {"doctor_id": assigned["id"], "unit_price": "200", "gst_percentage": "0"}
        configured = await call(admin, "PUT", url, draft)
        assert configured["effective_scope"] == "DOCTOR"
        assert configured["effective"]["service_code"] == f"OPD:DOCTOR:{assigned['id'].upper()}"
        deactivated = await call(admin, "PUT", url, {**draft, "is_active": False})
        assert not deactivated["configured"]["is_active"] and deactivated["effective_scope"] == "DEPARTMENT"


async def test_catalog_price_discount_payment_replay_and_paid_line_guards():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as admin,
        AsyncClient(transport=transport, base_url="http://test") as doctor,
        AsyncClient(transport=transport, base_url="http://test") as clerk,
        AsyncClient(transport=transport, base_url="http://test") as stranger,
        AsyncClient(transport=transport, base_url="http://test") as other_tech,
    ):
        await tenant(admin)
        await tenant(stranger)
        assigned = await invite(admin, doctor, "DOCTOR")
        await invite(admin, clerk, "BILLING_CLERK")
        patient, _ = await setup_visit(admin, assigned)
        await invite(stranger, other_tech, "LAB_TECHNICIAN")
        catalog = await lab_catalog(doctor)
        other_catalog = await lab_catalog(other_tech)
        bill = await call(admin, "POST", BILLING + "/bills", {
            "patient_id": patient["id"], "bill_type": "LAB",
            "items": [{"item_type": "OTHER", "description": "Manual setup line", "unit_price": "10"}],
        }, 201)
        url = f"{BILLING}/bills/{bill['id']}"
        payload = {"item_type": "LAB_TEST", "description": "Fake description", "unit_price": "0.01",
                   "tax_percent": "99", "catalog_type": "LAB_TEST", "catalog_id": catalog["id"]}
        await call(clerk, "POST", url + "/items", {**payload, "catalog_id": other_catalog["id"]}, 404)
        await call(clerk, "POST", url + "/items", {**payload, "discount_percent": 11}, 403)
        priced = await call(clerk, "POST", url + "/items", payload, 201)
        item = next(item for item in priced["items"] if item["item_type"] == "LAB_TEST")
        assert item["description"] == catalog["name"]
        assert Decimal(item["unit_price"]) == 80 and Decimal(item["tax_percent"]) == 0
        await call(clerk, "PUT", url + "/discount", {"amount": "9.01"}, 403)
        await call(clerk, "PUT", BILLING + "/upi-settings", {"upi_vpa": "synthetic@bank"}, 403)
        await call(admin, "PUT", BILLING + "/upi-settings", {"upi_vpa": "synthetic@bank"})
        qr = await call(admin, "GET", url + "/upi-qr")
        assert qr.headers["content-type"].startswith("image/svg+xml") and b"<svg" in qr.content
        await call(stranger, "GET", url + "/upi-qr", status=404)

        key = str(uuid4())

        async def pay(amount):
            return await clerk.post(url + "/payments", headers={"Idempotency-Key": key},
                                    json={"amount": amount, "payment_method": "UPI"})

        first, retry = await asyncio.gather(pay("90.00"), pay("90"))
        assert first.status_code == retry.status_code == 201, (first.text, retry.text)
        assert first.json()["receipt_number"] == retry.json()["receipt_number"]
        assert (await pay("89")).status_code == 409
        async with Redis.from_url(os.environ["REDIS_URL"]) as redis:
            redis_key = f"bill:pay:idem:{first.json()['id']}"
            assert 0 < await redis.ttl(redis_key) <= 86400
            await redis.delete(redis_key)
        assert (await pay("90")).json()["id"] == first.json()["id"]
        await call(admin, "GET", url + "/upi-qr", status=404)
        ledger = await call(admin, "GET", url + "/ledger")
        assert len(ledger["payments"]) == 1 and ledger["bill"]["payment_status"] == "PAID"
        refund = {"payment_id": first.json()["id"], "amount": "10", "reason": "Synthetic correction",
                  "refund_method": "UPI"}
        await call(clerk, "POST", url + "/refund", refund, 403)
        credit = await call(admin, "POST", url + "/refund", refund, 201)
        assert credit["credit_note_number"].startswith("CN-")
        owner = await asyncpg.connect(OWNER)
        try:
            for mutation in ("UPDATE bill_items SET unit_price=1 WHERE id=$1", "DELETE FROM bill_items WHERE id=$1"):
                with pytest.raises(asyncpg.CheckViolationError, match="immutable|append-only"):
                    await owner.execute(mutation, item["id"])
        finally:
            await owner.close()
