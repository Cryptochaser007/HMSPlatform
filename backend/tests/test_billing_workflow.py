"""Billing integration using the dedicated local PostgreSQL/Redis fixtures."""

import asyncio
import os
import re
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import pytest
from app.core.audit import _compute_hash, _safe_json
from app.main import app
from httpx import ASGITransport, AsyncClient

OWNER = os.environ.get("STAGE1_OWNER_URL")
pytestmark = pytest.mark.skipif(not OWNER, reason="Requires the isolated billing test database")
BILLING = "/api/v1/billing"
DEPARTMENT = "General Medicine (Internal Medicine)"
PASSWORD = "SyntheticOnly-Secure-2026"


async def call(client, method, url, payload=None, status=200):
    response = await client.request(method, url, json=payload)
    assert response.status_code == status, (url, response.status_code, response.text)
    if response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    return response


async def sign_in(client, email, password):
    await call(client, "POST", "/api/v1/auth/login", {"email": email, "password": password})
    client.headers["X-CSRF-Token"] = client.cookies["csrf_token"]


async def tenant(client):
    slug = "billing-" + uuid4().hex[:14]
    email = slug + "@example.org"
    await call(client, "POST", "/api/v1/tenants/register", {
        "hospital_name": "Synthetic Billing Hospital", "slug": slug, "admin_name": "Synthetic Admin",
        "admin_email": email, "admin_password": PASSWORD,
    }, 201)
    await sign_in(client, email, PASSWORD)
    return (await call(client, "GET", "/api/v1/auth/me"))["id"]


async def invite(admin, client, role):
    email = uuid4().hex + "@example.org"
    account = await call(admin, "POST", "/api/v1/auth/register", {
        "email": email, "password": PASSWORD, "full_name": "Synthetic Staff",
        "role": role, "department": DEPARTMENT,
    }, 201)
    await sign_in(client, email, PASSWORD)
    return account


async def setup_visit(admin, doctor):
    patient = await call(admin, "POST", "/api/v1/patients/", {
        "first_name": "Synthetic", "last_name": "Billing", "gender": "MALE",
        "date_of_birth": "1990-01-01", "phone": "9990001100",
        "state": "Maharashtra", "district": "Mumbai", "privacy_consent": True,
    }, 201)
    visit = await call(admin, "POST", "/api/v1/encounters/", {
        "patient_id": patient["id"], "doctor_id": doctor["id"],
        "encounter_type": "OPD", "department": DEPARTMENT,
    }, 201)
    return patient, visit


async def tariff(client, code, category, price, gst=0, hsn=None):
    return await call(client, "PUT", BILLING + "/tariffs", {
        "service_code": code, "service_name": "Synthetic service", "category": category,
        "unit_price": price, "gst_percentage": gst, "hsn_sac_code": hsn,
    })


async def lab_catalog(client):
    return await call(client, "POST", "/api/v1/lab/tests", {
        "name": "Synthetic lab test", "price": "80.00", "code": uuid4().hex[:14].upper(),
        "category": "Synthetic", "sample_type": "Synthetic",
    }, 201)


async def assert_chain(owner, hospital_id):
    entries = await owner.fetch("""
        SELECT id,user_id,action,entity_type,entity_id,created_at,hash_chain
        FROM audit_logs WHERE hospital_id=$1 ORDER BY created_at,id
    """, hospital_id)
    generated = 0
    for index, entry in enumerate(entries):
        if entry["entity_type"] != "BillItem":
            continue
        canonical = _safe_json({
            "id": str(entry["id"]), "user_id": str(entry["user_id"]), "action": entry["action"],
            "entity_type": entry["entity_type"], "entity_id": str(entry["entity_id"]),
            "old_value": None, "new_value": None, "created_at": entry["created_at"].isoformat(),
        })
        assert entry["hash_chain"] == _compute_hash(entries[index - 1]["hash_chain"], canonical or "")
        generated += 1
    assert generated >= 4


async def test_outpatient_sources_payments_refunds_and_pdf():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as outside,
        AsyncClient(transport=transport, base_url="https://test") as clinician,
        AsyncClient(transport=transport, base_url="https://test") as pharmacy,
    ):
        user_id = await tenant(admin)
        await tenant(outside)
        doctor = await invite(admin, clinician, "DOCTOR")
        await invite(admin, pharmacy, "PHARMACIST")
        patient, visit = await setup_visit(admin, doctor)
        await tariff(admin, "OPD:CONSULTATION", "OPD_CONSULT", "60")
        await tariff(admin, "OPD:DOCTOR:" + doctor["id"], "OPD_CONSULT", "100")
        await tariff(admin, "RADIOLOGY:CT", "RADIOLOGY", "90")
        await tariff(admin, "RADIOLOGY:CT:HEAD", "RADIOLOGY", "100", 5, "999316")
        await call(admin, "POST", f"/api/v1/encounters/{visit['id']}/start")
        await call(admin, "POST", f"/api/v1/encounters/{visit['id']}/complete")
        await call(admin, "POST", f"/api/v1/encounters/{visit['id']}/complete", status=400)

        test = await lab_catalog(clinician)
        keys = {"encounter_id": visit["id"], "patient_id": patient["id"]}
        lab = {**keys, "test_id": test["id"], "order_id": str(uuid4())}
        imaging = {**keys, "modality": "CT", "body_part": "Head", "order_id": str(uuid4())}
        for path, data in (("/api/v1/lab/orders", lab), ("/api/v1/radiology/orders", imaging)):
            results = await asyncio.gather(*[call(clinician, "POST", path, data, 201) for _ in range(2)])
            assert {order["id"] for order in results} == {data["order_id"]}
        await call(clinician, "PUT", f"/api/v1/lab/orders/{lab['order_id']}/collect")

        owner = await asyncpg.connect(OWNER)
        try:
            hid = await owner.fetchval("SELECT hospital_id FROM users WHERE id=$1", user_id)
            prescription = await owner.fetchval("""
                INSERT INTO prescriptions(hospital_id,encounter_id,doctor_id,status)
                VALUES($1,$2,$3,'SIGNED') RETURNING id
            """, hid, visit["id"], doctor["id"])
            drug = await owner.fetchval("""
                INSERT INTO drugs(hospital_id,name,generic_name,drug_type,strength,hsn_code)
                VALUES($1,'Synthetic medication','Synthetic','TABLET','Synthetic','3004') RETURNING id
            """, hid)
            batch = await owner.fetchval("""
                INSERT INTO drug_inventory(
                    hospital_id,drug_id,batch_number,expiry_date,quantity_in_stock,unit_price,mrp,gst_percentage
                ) VALUES($1,$2,'SYNTHETIC',current_date+30,5,10,112,12) RETURNING id
            """, hid, drug)
            item = await owner.fetchval("""
                INSERT INTO prescription_items(hospital_id,prescription_id,drug_id,drug_name,dosage,
                    frequency,route,duration_days,quantity)
                VALUES($1,$2,$3,'Synthetic','Synthetic','Synthetic','Oral',1,1) RETURNING id
            """, hid, prescription, drug)
            dispense = {"dispensing_id": str(uuid4()), "drug_inventory_id": str(batch),
                        "prescription_item_id": str(item), "quantity": 1}
            for _ in range(2):
                await call(pharmacy, "POST", f"/api/v1/pharmacy/dispense?patient_id={patient['id']}", dispense)
            assert await owner.fetchval("SELECT quantity_in_stock FROM drug_inventory WHERE id=$1", batch) == 4
            result = await call(admin, "GET", BILLING + "/bills?department=PHARMACY&search=Synthetic%20Billing")
            assert result["total"] == 1
            bill = result["items"][0]
            doctor_filter = "?doctor_id=" + doctor["id"]
            assert (await call(admin, "GET", BILLING + "/invoice-doctors"))[0]["id"] == doctor["id"]
            await call(clinician, "GET", BILLING + "/invoice-doctors", status=403)
            filtered = await call(admin, "GET", BILLING + "/bills" + doctor_filter)
            assert filtered["total"] == 1 and filtered["items"][0]["visit_doctor"] == doctor["full_name"]
            assert await call(outside, "GET", BILLING + "/invoice-doctors") == []
            assert not (await call(outside, "GET", BILLING + "/bills" + doctor_filter))["items"]
            assert not (await call(admin, "GET", BILLING + "/bills?doctor_id=" + str(uuid4())))["total"]
            assert bill["bill_number"] in (await call(admin, "GET", BILLING + "/export/csv" + doctor_filter)).text
            assert bill["uhid"] == patient["registration_number"]
            assert Decimal(bill["subtotal"]) == 380
            assert Decimal(bill["tax_amount"]) == 17
            assert Decimal(bill["total_amount"]) == 397
            assert {line["rcm_department"] for line in bill["items"]} == {"OPD", "LAB", "RADIOLOGY", "PHARMACY"}
            assert len(bill["items"]) == 4
            await assert_chain(owner, hid)

            url = BILLING + "/bills/" + bill["id"]
            await call(outside, "GET", url + "/ledger", status=404)
            await call(outside, "GET", url + "/pdf", status=404)
            await call(outside, "POST", "/api/v1/lab/orders", lab, 403)
            await call(clinician, "POST", url + "/payments", {"amount": 10, "payment_method": "CASH"}, 403)
            assert await call(outside, "GET", BILLING + "/tariffs") == []

            await call(admin, "PUT", url + "/payer-splits", {"shares": {"SELF_PAY": 5000, "INSURANCE_TPA": 5000}})
            first = {"amount": "198.50", "payer": "SELF_PAY", "payment_method": "UPI", "payment_id": str(uuid4()),
                     "transaction_reference": "SYNTHETICPRIVATE1234"}
            receipt = await call(admin, "POST", url + "/payments", first, 201)
            assert receipt["transaction_reference"].endswith("1234")
            assert "SYNTHETICPRIVATE" not in receipt["transaction_reference"]
            assert await call(admin, "POST", url + "/payments", first, 201) == receipt
            await call(admin, "POST", url + "/payments", {**first, "payment_id": str(uuid4())}, 409)
            balance = await call(admin, "GET", url)
            assert balance["payment_status"] == "PARTIAL" and Decimal(balance["balance_due"]) == Decimal("198.50")
            second = await call(admin, "POST", BILLING + "/payments", {
                "bill_id": bill["id"], "amount": "198.50", "payer": "INSURANCE_TPA", "payment_method": "NEFT",
            }, 201)
            assert re.fullmatch(r"RCP-\d{8}-\d{4,}", receipt["receipt_number"])
            assert int(second["receipt_number"].split("-")[-1]) == int(receipt["receipt_number"].split("-")[-1]) + 1
            assert (await call(admin, "GET", url))["payment_status"] == "PAID"

            refund_input = {"payment_id": receipt["id"], "amount": "198.50", "reason": "Synthetic return",
                            "refund_method": "UPI", "refund_id": str(uuid4())}
            credit = await call(admin, "POST", url + "/refunds", refund_input, 201)
            assert await call(admin, "POST", url + "/refunds", refund_input, 201) == credit
            await call(admin, "POST", url + "/refunds", {**refund_input, "refund_id": str(uuid4())}, 409)
            details = await call(admin, "GET", url + "/ledger")
            assert Decimal(details["bill"]["total_amount"]) == Decimal("198.50")
            assert Decimal(details["bill"]["balance_due"]) == 0
            assert all(Decimal(payer["balance_due"]) == 0 for payer in details["payers"])
            assert len(details["payments"]) == 2 and len(details["refunds"]) == 1
            day = datetime.fromisoformat(receipt["payment_date"]).astimezone(timezone(timedelta(hours=5, minutes=30))).date()
            shift = await call(admin, "GET", BILLING + "/eod-summary?date=" + str(day))
            assert (shift["received"], shift["refunds"], shift["net_collections"]) == (397, 198.5, 198.5)
            export = await call(admin, "GET", BILLING + f"/export/csv?kind=receipts&date_from={day}&date_to={day}")
            for paid in (receipt, second):
                assert export.text.count(paid["receipt_number"]) == 1
            second_credit = {**refund_input, "payment_id": second["id"], "refund_id": str(uuid4()), "refund_method": "NEFT"}
            await call(admin, "POST", url + "/refunds", second_credit, 201)
            assert (await call(admin, "GET", url))["payment_status"] == "REFUNDED"
            with pytest.raises(asyncpg.CheckViolationError, match="append-only"):
                await owner.execute("UPDATE payments SET amount=0 WHERE id=$1", receipt["id"])
            with pytest.raises(asyncpg.CheckViolationError, match="append-only"):
                await owner.execute("DELETE FROM bill_refunds WHERE id=$1", credit["id"])

            for suffix in ("/pdf", "/pdf?receipt_id=" + receipt["id"], "/pdf?credit_id=" + credit["id"]):
                pdf = await call(admin, "GET", url + suffix)
                assert pdf.headers["content-type"] == "application/pdf"
                assert {"private", "no-store"} <= {
                    item.strip() for item in pdf.headers["cache-control"].split(",")
                }
                assert pdf.content.startswith(b"%PDF-")
            assert Decimal((await call(admin, "GET", BILLING + "/summary"))["total_collected"]) == 0
        finally:
            await owner.close()


async def test_ipd_adopts_open_invoice_and_missing_tariffs_block_payment():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as clinician,
    ):
        await tenant(admin)
        doctor = await invite(admin, clinician, "DOCTOR")
        patient, visit = await setup_visit(admin, doctor)
        test = await lab_catalog(clinician)
        source = {"encounter_id": visit["id"], "patient_id": patient["id"]}
        await call(clinician, "POST", "/api/v1/lab/orders", {**source, "test_id": test["id"]}, 201)
        ledger_id = (await call(admin, "GET", BILLING + "/bills"))["items"][0]["id"]
        await call(admin, "POST", "/api/v1/wards/setup", {"mode": "INPATIENT", "wards": [
            {"name": "Synthetic Ward", "ward_type": "GENERAL", "floor": 1, "total_beds": 1}
        ]})
        beds = await call(admin, "GET", "/api/v1/ipd/beds")
        case = await call(admin, "POST", "/api/v1/ipd/admissions", {
            "encounter_id": visit["id"], "bed_id": beds[0]["id"],
        }, 201)
        assert case["bill_id"] == ledger_id
        await call(clinician, "POST", "/api/v1/radiology/orders", {**source, "modality": "CT", "body_part": "Head"}, 201)
        url = BILLING + "/bills/" + ledger_id
        bill = await call(admin, "GET", url)
        assert bill["bill_type"] == "IPD" and bill["has_unpriced_items"]
        await call(admin, "POST", url + "/payments", {"amount": "80", "payment_method": "CARD"}, 409)
        unpriced = next(line for line in bill["items"] if line["ipd_unpriced"])
        priced = await call(admin, "PUT", url + "/items/" + unpriced["id"] + "/pricing", {
            "unit_price": 20, "gst_percentage": 0,
        })
        assert not priced["has_unpriced_items"]
        assert Decimal(priced["total_amount"]) == 100
        assert (await call(admin, "GET", BILLING + "/summary"))["active_ipd_bills"] == 1
        await call(admin, "POST", url + "/payments", {"amount": "100", "payment_method": "CARD"}, 201)
        ipd_ledger = await call(admin, "GET", f"/api/v1/ipd/admissions/{case['admission_id']}/bill")
        assert ipd_ledger["payment_status"] == "PAID"


async def test_ad_hoc_discount_and_concurrent_payment_guard():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as admin:
        await tenant(admin)
        patient = await call(admin, "POST", "/api/v1/patients/", {
            "first_name": "Synthetic", "last_name": "Cashier", "gender": "MALE",
            "date_of_birth": "1990-01-01", "phone": "9990001100",
            "state": "Maharashtra", "district": "Mumbai", "privacy_consent": True,
        }, 201)
        item = {
            "item_type": "OTHER", "description": "Synthetic service",
            "quantity": 2, "unit_price": "40", "discount_percent": 25,
            "reference_id": str(uuid4()),
        }
        payload = {
            "patient_id": patient["id"], "bill_type": "PROCEDURE", "items": [item],
            "reference_id": str(uuid4()), "discount_amount": "10",
        }
        bill = await call(admin, "POST", BILLING + "/bills", payload, 201)
        duplicate = await call(admin, "POST", BILLING + "/bills", payload, 201)
        assert duplicate["id"] == bill["id"]
        assert Decimal(bill["subtotal"]) == 80
        assert Decimal(bill["discount_amount"]) == 30
        assert Decimal(bill["total_amount"]) == 50
        url = BILLING + "/bills/" + bill["id"]
        appended = await call(admin, "POST", url + "/items", {
            **item, "reference_id": str(uuid4()), "quantity": 1, "unit_price": 5, "discount_percent": 0,
        }, 201)
        assert Decimal(appended["total_amount"]) == 55
        receipts = await asyncio.gather(*[
            admin.post(url + "/payments", json={
                "amount": 55, "payment_method": method, "payment_id": str(uuid4()),
            }) for method in ("CASH", "CARD")
        ])
        assert sorted(result.status_code for result in receipts) == [201, 409]
        ledger = await call(admin, "GET", url + "/ledger")
        assert len(ledger["payments"]) == 1 and ledger["bill"]["payment_status"] == "PAID"
        await call(admin, "PUT", url + "/discount", {"amount": 20}, 409)


async def test_ist_receipts_and_eod_at_midnight():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as admin:
        await tenant(admin)
        patient = await call(admin, "POST", "/api/v1/patients/", {
            "first_name": "Synthetic", "last_name": "Midnight", "gender": "MALE",
            "date_of_birth": "1990-01-01", "phone": "9990001100", "state": "Maharashtra",
            "district": "Mumbai", "privacy_consent": True,
        }, 201)
        bill = await call(admin, "POST", BILLING + "/bills", {
            "patient_id": patient["id"], "bill_type": "PROCEDURE", "reference_id": str(uuid4()),
            "items": [{"item_type": "OTHER", "description": "Synthetic", "quantity": 1,
                       "unit_price": 500, "reference_id": str(uuid4())}],
        }, 201)
        receipts = []
        midnight = datetime(2026, 12, 23, 18, 30, tzinfo=UTC)
        for moment, amount in [(midnight - timedelta(seconds=1), 200), (midnight, 300)]:
            with patch("app.services.billing_service.datetime", wraps=datetime) as clock:
                clock.now.return_value = moment
                receipt = await call(admin, "POST", BILLING + "/bills/" + bill["id"] + "/payments",
                                     {"amount": amount, "payment_method": "CASH", "payment_id": str(uuid4())}, 201)
                receipts.append(receipt["receipt_number"])
        for index, (day, amount) in enumerate([("2026-12-23", 200), ("2026-12-24", 300)]):
            shift = await call(admin, "GET", BILLING + "/eod-summary?date=" + day)
            assert shift["received"] == shift["net_collections"] == amount
            csv = await call(admin, "GET", BILLING + f"/export/csv?kind=receipts&date_from={day}&date_to={day}")
            assert receipts[index] in csv.text and receipts[1-index] not in csv.text
