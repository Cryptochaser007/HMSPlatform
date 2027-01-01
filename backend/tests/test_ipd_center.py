"""Command-center integration against disposable PostgreSQL and Redis."""

import asyncio
import json
import os
import re
from uuid import uuid4

import asyncpg
import pytest
from app.abdm.client import ABDMError
from app.abdm.fidelius import decrypt_fhir_bundle, encrypt_fhir_bundle, generate_ephemeral_keypair
from app.core.database import async_session_factory
from app.main import app
from app.services.ipd_abdm import discharge_bundle
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

OWNER = os.environ.get("STAGE1_OWNER_URL")
pytestmark = pytest.mark.skipif(
    not OWNER, reason="Requires isolated PostgreSQL/Redis with IPD migration"
)


async def register(client, slug):
    email = f"{slug}@example.org"
    payload = {
        "hospital_name": "Synthetic IPD Hospital",
        "slug": slug,
        "admin_name": "Test Administrator",
        "admin_email": email,
        "admin_password": "PrivateTestPassword!123",
    }
    response = await client.post("/api/v1/tenants/register", json=payload)
    assert response.status_code == 201, response.text
    await login(client, email)
    return (await client.get("/api/v1/auth/me")).json()["id"]


async def login(client, email):
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "PrivateTestPassword!123"}
    )
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = client.cookies["csrf_token"]


@pytest.mark.asyncio
@pytest.mark.parametrize("icu_only", [False, True])
async def test_ipd_admission_billing_emar_and_discharge(icu_only):
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as doctor,
        AsyncClient(transport=transport, base_url="https://test") as nurse,
        AsyncClient(transport=transport, base_url="https://test") as pharmacist,
        AsyncClient(transport=transport, base_url="https://test") as other,
    ):

        async def call(client, method, path, data=None, status=200):
            result = await client.request(method, path, json=data)
            assert result.status_code == status, (path, result.status_code, result.text)
            return result.json()

        base = "/api/v1/ipd"
        token = uuid4().hex[:12]
        admin_id = await register(admin, "ipd-" + token)
        await register(other, "outside-" + token)
        for role, client in (("DOCTOR", doctor), ("NURSE", nurse), ("PHARMACIST", pharmacist)):
            email = f"{role.lower()}-{token}@example.org"
            profile = await call(
                admin,
                "POST",
                "/api/v1/auth/register",
                {
                    "email": email,
                    "password": "PrivateTestPassword!123",
                    "full_name": "Synthetic Staff",
                    "role": role,
                    "department": "General Medicine (Internal Medicine)",
                },
                201,
            )
            await login(client, email)
            if role == "DOCTOR":
                doctor_id = profile["id"]

        await call(
            admin,
            "POST",
            "/api/v1/wards/setup",
            {
                "mode": "INPATIENT",
                "wards": [
                    {"name": "General IPD", "ward_type": "GENERAL", "floor": 1, "total_beds": 1},
                    {"name": "ICU IPD", "ward_type": "ICU", "floor": 2, "total_beds": 1},
                ],
            },
        )
        first, target = await call(admin, "GET", base + "/beds")
        await call(
            admin,
            "PUT",
            base + f"/beds/{first['id']}/tariff",
            {"bed_daily": "2400", "nursing_daily": "480"},
        )
        pid = (
            await call(
                admin,
                "POST",
                "/api/v1/patients/",
                {
                    "first_name": "Synthetic",
                    "last_name": "Inpatient",
                    "date_of_birth": "1990-01-01",
                    "gender": "MALE",
                    "phone": "9990001100",
                    "state": "Maharashtra", "district": "Mumbai", "privacy_consent": True,
                    "insurance_info": {"insurer_name": "Test Insurer", "policy_number": "SYNTHETIC"},
                },
                201,
            )
        )["id"]
        encounter = (
            await call(
                admin,
                "POST",
                "/api/v1/encounters/",
                {
                    "patient_id": pid,
                    "doctor_id": doctor_id,
                    "encounter_type": "OPD",
                    "department": "General Medicine (Internal Medicine)",
                },
                201,
            )
        )["id"]
        await call(admin, "PUT", base + f"/beds/{target['id']}/tariff",
                   {"bed_daily": "500", "nursing_daily": "0"})
        if icu_only:
            from datetime import UTC, datetime, timedelta
            from decimal import Decimal

            from app.services.billing_service import billing_service

            admission = await call(admin, "POST", base + "/admissions",
                                   {"encounter_id": encounter, "bed_id": target["id"]}, 201)
            case = base + "/admissions/" + admission["admission_id"]
            await call(admin, "PUT", base + "/charge-tariffs", {"code": "SUPPLY:TEST", "price": "169.82"})
            await call(nurse, "POST", case + "/supplies",
                       {"event_id": str(uuid4()), "code": "TEST", "quantity": 1}, 201)
            initial = await call(admin, "GET", case + "/bill")
            assert initial["total_amount"] == initial["payers"][0]["allocated"] == 169.82
            assert initial["last_transfer_at"] is None
            statement = base + "/bills/" + initial["id"] + "/statement/pdf"
            assert not initial["settlement"]["ready"]
            assert (await admin.get(statement)).content.startswith(b"%PDF-")
            await call(other, "GET", statement, status=404)
            await call(doctor, "GET", statement, status=403)
            clock = datetime.fromisoformat(initial["stays"][0]["started_at"]) + timedelta(minutes=5)
            owner = await asyncpg.connect(OWNER)
            try:
                tenant = str(await owner.fetchval("SELECT hospital_id FROM users WHERE id=$1", admin_id))
            finally:
                await owner.close()

            async def five_minutes():
                async with async_session_factory() as session:
                    await session.execute(text("SELECT set_config('app.current_hospital_id',:hid,true)"),
                                          {"hid": tenant})
                    return await billing_service.open_stay_lines(session, initial["id"], clock)

            bed, nursing = await five_minutes()
            assert bed["total"] == Decimal("1.74") and nursing["total"] == bed["gst"] == 0
            await call(admin, "PUT", "/api/v1/billing/tariffs",
                       {"service_code": "BED_CHARGE", "service_name": "Synthetic bed",
                        "category": "IPD_BED", "unit_price": 500, "gst_percentage": 5})
            bed, nursing = await five_minutes()
            assert bed["gst"] == Decimal("0.09") and bed["total"] == Decimal("1.83")
            refreshed = await call(admin, "GET", case + "/bill")
            assert refreshed["items"] == initial["items"] and refreshed["payers"] == initial["payers"]
            url = case + "/advances"
            deposit = {"request_id": str(uuid4()), "amount": "5000.25", "method": "CASH", "depositor": "RELATIVE",
                       "depositor_name": "Test Relative", "relationship": "Sibling", "mobile": "9999999999"}
            for denied in (doctor, nurse):
                await call(denied, "POST", url, deposit, 403)
            await call(other, "POST", url, deposit, 404)
            await call(admin, "POST", url, dict(deposit, depositor_name=None), 422)
            for invalid in ("-1", "0", "0.001"):
                await call(admin, "POST", url, dict(deposit, amount=invalid), 422)
            pair = await asyncio.gather(*(call(admin, "POST", url, deposit, 201) for _ in range(2)))
            assert pair[0] == pair[1] and pair[0]["receipt_number"].startswith("ADV-")
            await call(admin, "POST", url, dict(deposit, amount=1), 409)
            from io import BytesIO

            from PIL import Image

            header = BytesIO()
            Image.new("RGB", (900, 160), "teal").save(header, "PNG")
            assert (await admin.put("/api/v1/tenants/document-header", content=header.getvalue(),
                                    headers={"Content-Type": "image/png"})).status_code == 200
            pdf = url + "/" + pair[0]["receipt_number"] + "/pdf"
            assert b"/Subtype /Image" in (await admin.get(pdf)).content
            await call(other, "GET", pdf, status=404)
            await call(nurse, "GET", pdf, status=403)
            digital = dict(deposit, request_id=str(uuid4()), amount=10, method="UPI")
            await call(admin, "POST", url, digital, 422)
            digital["reference"] = "TEST1234"
            await call(admin, "POST", url, digital, 201)
            await call(admin, "POST", url, dict(digital, request_id=str(uuid4())), 409)
            after = await call(admin, "GET", case + "/bill")
            assert after["advance_balance"] == 5010.25 and len(after["advances"]) == 2
            assert after["items"] == initial["items"] and after["payers"] == initial["payers"]
            await call(admin, "POST", case + "/settlement", status=409)
            move = url + "/" + pair[0]["receipt_number"] + "/movements"
            application = {"kind": "APPLY", "request_id": str(uuid4()), "amount": "169.82"}
            await call(other, "POST", move, application, 404)
            await call(nurse, "POST", move, application, 403)
            await call(admin, "POST", move, dict(application, amount=170), 409)
            await call(admin, "POST", case + "/payments", {"payment_id": str(uuid4()), "amount": 1,
                       "payment_method": "ADVANCE", "payer": "SELF_PAY"}, 422)
            applied = await asyncio.gather(*(call(admin, "POST", move, application, 201) for _ in range(2)))
            assert applied[0] == applied[1]
            await call(admin, "POST", move, dict(application, amount=1), 409)
            credit = {"kind": "REFUND", "request_id": str(uuid4()), "amount": "10", "reason": "Test refund"}
            await call(admin, "POST", move, credit, 422)
            credit["funds_returned"] = True
            await call(admin, "POST", move, dict(credit, amount=5000), 409)
            await call(admin, "POST", move, dict(credit, amount="4830.43"), 409)
            await call(admin, "POST", move, dict(credit, amount="4830.43", override=True), 409)
            refunded = await call(admin, "POST", move, credit, 201)
            assert refunded == await call(admin, "POST", move, credit, 201)
            voucher = case + "/returns/" + refunded["document_number"] + "/pdf"
            assert b"/Subtype /Image" in (await admin.get(voucher)).content
            await call(other, "GET", voucher, status=404)
            updated = await call(admin, "GET", case + "/bill")
            assert updated["advance_balance"] == 4830.43 and updated["payers"][0]["balance_due"] == 0
            await call(admin, "POST", case + "/post-final-stay")
            await call(admin, "POST", case + "/settlement", status=409)
            final = await call(admin, "GET", case + "/bill")
            extra = final["payers"][0]["balance_due"]
            if extra:
                await call(admin, "POST", move, dict(application, request_id=str(uuid4()), amount=extra), 201)
            updated = await call(admin, "GET", case + "/bill")
            assert updated["shares_locked"]
            for receipt in updated["advances"]:
                await call(admin, "POST", url + "/" + receipt["receipt_number"] + "/movements",
                           dict(credit, request_id=str(uuid4()), amount=receipt["available"]), 201)
            await call(admin, "POST", case + "/settlement")
            settled = await call(admin, "GET", case + "/bill")
            assert settled["settlement"]["ready"] and settled["settlement"]["direct"] == 0
            # A short settled admission should print on one sheet, including its refund.
            pdf = (await admin.get(statement)).content
            assert pdf.startswith(b"%PDF-") and b"/Subtype /Image" in pdf
            assert len(re.findall(rb"/Type\s*/Page\b", pdf)) == 1
            day = datetime.fromisoformat(updated["advances"][0]["received_at"])
            day_str = (day.astimezone(UTC) + timedelta(hours=5, minutes=30)).date().isoformat()
            shift = await call(admin, "GET", "/api/v1/billing/eod-summary?date=" + day_str)
            assert shift["net_collections"] == 0 and shift["net_funds"] == pytest.approx(169.82+extra)
            assert sum(row["closing"] for row in shift["advances"]) == 0
            return

        package = (
            await call(
                admin,
                "POST",
                base + "/packages",
                {
                    "name": "Synthetic package",
                    "price": 100,
                    "inclusion_codes": ["NURSING", "SUPPLY:COVERED"],
                },
                201,
            )
        )["id"]
        input = {"encounter_id": encounter, "bed_id": first["id"], "package_id": package}
        requests = await asyncio.gather(
            admin.post(base + "/admissions", json=input),
            admin.post(base + "/admissions", json=input),
        )
        assert sorted(r.status_code for r in requests) == [201, 409], [r.text for r in requests]
        aid = next(r.json()["admission_id"] for r in requests if r.status_code == 201)
        case = base + f"/admissions/{aid}"
        assert (await call(nurse, "GET", case))["full_name"] == "Synthetic Inpatient"
        await call(other, "GET", case, status=404)
        await call(other, "GET", case + "/bill", status=404)
        await call(nurse, "GET", case + "/bill", status=403)
        assert (await call(admin, "GET", case + "/patient-insurance"))["policy_number"] == "SYNTHETIC"
        assert await call(admin, "GET", case + "/preauth") is None
        await call(nurse, "GET", case + "/patient-insurance", status=403)
        await call(admin, "PUT", case + "/payer-splits", {"shares": {"INSURANCE_TPA": 10000}})
        await call(
            admin,
            "PUT",
            case + "/preauth",
            {
                "insurer_name": "Test Insurer",
                "policy_number": "SYNTHETIC",
                "approved_amount": 1000,
                "status": "APPROVED",
            },
        )
        for code, price in (("COVERED", 100), ("OUTSIDE", 150)):
            await call(
                admin, "PUT", base + "/charge-tariffs", {"code": "SUPPLY:" + code, "price": price}
            )
            event = {"event_id": str(uuid4()), "code": code, "quantity": 1}
            await call(nurse, "POST", case + "/supplies", event, 201)
            await call(nurse, "POST", case + "/supplies", event, 201)

        owner = await asyncpg.connect(OWNER)
        try:
            await owner.execute(
                "UPDATE ipd_bed_stays SET started_at=now()-interval '6 hours' WHERE admission_id=$1",
                aid,
            )
            transfer = await call(
                doctor,
                "POST",
                case + "/transfers",
                {"bed_id": target["id"], "reason": "Synthetic transfer"},
                201,
            )
            assert any(
                row["status"] == "HOUSEKEEPING" for row in await call(admin, "GET", base + "/beds")
            )
            await call(
                admin, "PUT", base + f"/beds/{first['id']}/status", {"status": "AVAILABLE"}, 409
            )
            await call(nurse, "PUT", base + f"/beds/{first['id']}/status", {"status": "CLEANING"})
            await call(nurse, "PUT", base + f"/beds/{first['id']}/status", {"status": "COMPLETE"})
            amounts = await call(admin, "GET", case + "/bill")
            previous, current = amounts["stays"]
            assert previous["ended_at"] == amounts["last_transfer_at"] == current["started_at"]
            assert current["ended_at"] is None
            assert previous["lines"][1]["included"] and previous["lines"][1]["total"] == 0
            assert previous["lines"][0]["total"] == pytest.approx(600, abs=0.05)
            assert sum(line["total"] for line in current["lines"]) == amounts["estimated_unposted_stay"]
            lines = {row["ipd_charge_code"]: row for row in amounts["items"]}
            assert lines["BED_CHARGE"]["total"] == pytest.approx(600, abs=0.05)
            assert lines["NURSING"]["is_package_included"] and lines["NURSING"]["total"] == 0
            assert (
                lines["SUPPLY:COVERED"]["is_package_included"]
                and lines["SUPPLY:OUTSIDE"]["total"] == 150
            )
            assert not await owner.fetchval(
                "SELECT reason='Synthetic transfer' FROM bed_transfer_logs WHERE id=$1",
                transfer["id"],
            )
            assert {
                row["threshold"] for row in await call(admin, "GET", base + "/billing-alerts")
            } == {80}
            assert await call(admin, "GET", base + f"/billing-alerts?admission_id={aid}")
            assert not await call(admin, "GET", base + f"/billing-alerts?admission_id={uuid4()}")
            for price, threshold in ((100, 95), (100, 100)):
                code = f"EXTRA{threshold}"
                await call(
                    admin,
                    "PUT",
                    base + "/charge-tariffs",
                    {"code": "SUPPLY:" + code, "price": price},
                )
                await call(
                    nurse,
                    "POST",
                    case + "/supplies",
                    {"code": code, "event_id": str(uuid4()), "quantity": 1},
                    201,
                )
                assert threshold in {
                    row["threshold"] for row in await call(admin, "GET", base + "/billing-alerts")
                }

            hid = await owner.fetchval("SELECT hospital_id FROM users WHERE id=$1", admin_id)
            rx = await owner.fetchval(
                """
                INSERT INTO prescriptions (hospital_id,encounter_id,doctor_id,status)
                VALUES ($1,$2,$3,'SIGNED') RETURNING id
            """,
                hid,
                encounter,
                doctor_id,
            )
            drug = await owner.fetchval(
                """
                INSERT INTO drugs(hospital_id,name,generic_name,drug_type,strength)
                VALUES ($1,'Synthetic drug','Synthetic generic','TABLET','Test strength') RETURNING id
            """,
                hid,
            )
            batch = await owner.fetchval(
                """
                INSERT INTO drug_inventory(hospital_id,drug_id,batch_number,expiry_date,quantity_in_stock,unit_price,mrp)
                VALUES ($1,$2,'Synthetic batch',current_date+30,10,12,25) RETURNING id
            """,
                hid,
                drug,
            )
            item = await owner.fetchval(
                """
                INSERT INTO prescription_items(hospital_id,prescription_id,drug_id,drug_name,dosage,
                     frequency,route,duration_days,quantity)
                VALUES($1,$2,$3,'Test medication','Test dose','Test frequency','Oral',1,1) RETURNING id
            """,
                hid,
                rx,
                drug,
            )
            scheduled = await owner.fetchval("SELECT now()")
            sid = (
                await call(
                    doctor,
                    "POST",
                    case + "/emar",
                    {
                        "prescription_item_id": str(item),
                        "administration_type": "SCHEDULED",
                        "scheduled_time": scheduled.isoformat(),
                    },
                    201,
                )
            )["id"]
            await call(
                nurse, "POST", base + f"/emar/{sid}/administrations", {"status": "GIVEN"}, 409
            )
            await call(
                nurse, "POST", base + f"/emar/{sid}/administrations", {"status": "HELD"}, 422
            )
            await call(
                nurse,
                "POST",
                base + f"/emar/{sid}/administrations",
                {"status": "HELD", "remarks": "Synthetic hold"},
                201,
            )
            assert (await call(nurse, "GET", case + "/emar"))[0]["status"] == "HELD"
            await call(
                nurse,
                "POST",
                base + f"/emar/{sid}/administrations",
                {"status": "HELD", "remarks": "Duplicate"},
                404,
            )
            await call(
                nurse,
                "POST",
                base + "/icu/telemetry",
                {
                    "admission_id": aid,
                    "bed_id": target["id"],
                    "source": "MANUAL_ENTRY",
                    "heart_rate": 72,
                    "recorded_at": scheduled.isoformat(),
                },
                201,
            )
            assert (await call(doctor, "GET", case + "/icu"))[0]["heart_rate"] == 72
            assert await owner.fetchval(
                """
                SELECT heart_rate IS NULL AND encrypted_readings LIKE 'v1:%'
                FROM icu_telemetry_readings WHERE admission_id=$1
            """,
                aid,
            )
            dispense = {
                "dispensing_id": str(uuid4()),
                "drug_inventory_id": str(batch),
                "prescription_item_id": str(item),
                "quantity": 1,
            }
            pharmacy = f"/api/v1/pharmacy/dispense?patient_id={pid}"
            for _ in range(2):
                await call(pharmacist, "POST", pharmacy, dispense, 200)
            await call(
                pharmacist, "POST", pharmacy, {**dispense, "dispensing_id": str(uuid4())}, 409
            )
            assert (
                await owner.fetchval(
                    "SELECT quantity_in_stock FROM drug_inventory WHERE id=$1", batch
                )
                == 9
            )
            billing = await call(admin, "GET", case + "/bill")
            medicines = [line for line in billing["items"] if line["ipd_charge_code"] == "MEDICINE"]
            assert len(medicines) == 1 and medicines[0]["total"] == 25
            next_dose = (
                await call(
                    doctor,
                    "POST",
                    case + "/emar",
                    {
                        "prescription_item_id": str(item),
                        "administration_type": "STAT",
                        "scheduled_time": (await owner.fetchval("SELECT now()")).isoformat(),
                    },
                    201,
                )
            )["id"]
            await call(
                nurse, "POST", base + f"/emar/{next_dose}/administrations", {"status": "GIVEN"}, 201
            )
            assert {entry["status"] for entry in await call(nurse, "GET", case + "/emar")} == {
                "HELD",
                "GIVEN",
            }
            test_id = await owner.fetchval(
                """
                INSERT INTO lab_tests(hospital_id,name,code,category,sample_type,turnaround_hours,price)
                VALUES($1,'Synthetic test',$2,'Synthetic','Test',24,75) RETURNING id
            """,
                hid,
                token.upper(),
            )
            lab = await call(
                doctor,
                "POST",
                "/api/v1/lab/orders",
                {"encounter_id": encounter, "patient_id": pid, "test_id": str(test_id)},
                201,
            )
            assert lab["id"]
            assert any(
                line["ipd_charge_code"] == "LAB:" + token.upper() and line["total"] == 75
                for line in (await call(admin, "GET", case + "/bill"))["items"]
            )
            await call(admin, "POST", case + "/abdm/link", {"link_token": "synthetic"}, 403)
            imaging = await call(
                doctor,
                "POST",
                "/api/v1/radiology/orders",
                {
                    "encounter_id": encounter,
                    "patient_id": pid,
                    "modality": "CT",
                    "body_part": "Synthetic anatomy",
                },
                201,
            )
            assert imaging["id"]
            bill = await call(admin, "GET", case + "/bill")
            assert any(
                line["ipd_charge_code"] == "RADIOLOGY:CT" and line["ipd_unpriced"]
                for line in bill["items"]
            )
            await call(admin, "POST", case + "/settlement", status=409)
            await call(
                admin, "PUT", base + "/charge-tariffs", {"code": "RADIOLOGY:CT", "price": 350}
            )
            anesthetist = (
                await call(
                    admin,
                    "POST",
                    "/api/v1/auth/register",
                    {
                        "email": f"anaesthesia-{token}@example.org",
                        "password": "PrivateTestPassword!123",
                        "full_name": "Synthetic Anaesthetist",
                        "role": "DOCTOR",
                        "department": "General Medicine (Internal Medicine)",
                    },
                    201,
                )
            )["id"]
            surgery = (
                await call(
                    doctor,
                    "POST",
                    case + "/ot",
                    {
                        "surgeon_id": doctor_id,
                        "anesthetist_id": anesthetist,
                        "ot_room": "OT-01",
                        "procedure_name": "Synthetic procedure",
                        "scheduled_start": scheduled.isoformat(),
                        "surgeon_fee": 110,
                        "ot_charges": 200,
                    },
                    201,
                )
            )["id"]
            await call(doctor, "PUT", base + f"/ot/{surgery}/status", {"status": "IN_PROGRESS"})
            await call(doctor, "PUT", base + f"/ot/{surgery}/status", {"status": "COMPLETED"})
            await call(doctor, "PUT", base + f"/ot/{surgery}/status", {"status": "COMPLETED"}, 409)
            bill = await call(admin, "GET", case + "/bill")
            fees = [
                line["total"]
                for line in bill["items"]
                if line["ipd_charge_code"] in {"OT_ROOM", "SURGEON_FEE"}
            ]
            assert sorted(fees) == [110, 200]
            await call(
                admin,
                "PUT",
                case + "/payer-splits",
                {"shares": {"SELF_PAY": 1000, "INSURANCE_TPA": 6000, "CORPORATE": 3000}},
            )

            template = (
                await call(
                    doctor,
                    "PUT",
                    base + "/discharge-templates",
                    {"specialty": "Test Specialty", "sections": ["Overview"]},
                )
            )["id"]
            summary = {
                "template_id": template,
                "discharge_type": "NORMAL",
                "sections": {"Overview": "Synthetic discharge"},
            }
            await call(doctor, "POST", case + "/discharge", summary, 409)
            await call(admin, "POST", case + "/settlement")
            await call(doctor, "POST", case + "/discharge", summary, 409)
            posted = await call(admin, "GET", case + "/bill")
            assert len(posted["payers"]) == 3
            for payer in posted["payers"]:
                request = {
                    "payment_id": str(uuid4()),
                    "payer": payer["payer"],
                    "payment_method": "NEFT",
                    "amount": str(payer["allocated"]),
                }
                await call(admin, "POST", case + "/payments", request, 201)
                await call(admin, "POST", case + "/payments", request, 201)
            finish = await call(doctor, "POST", case + "/discharge", summary, 201)
            reprint = await admin.get(base + "/bills/" + posted["id"] + "/statement/pdf")
            assert reprint.content.startswith(b"%PDF-") and "no-store" in reprint.headers["cache-control"]
            assert (await call(doctor, "GET", case + "/discharge"))["summary_payload"]["sections"][
                "Overview"
            ] == "Synthetic discharge"
            assert await owner.fetchval(
                "SELECT summary_payload LIKE 'v1:%' FROM ipd_discharges WHERE id=$1", finish["id"]
            )
            assert any(
                row["status"] == "HOUSEKEEPING" for row in await call(admin, "GET", base + "/beds")
            )
            reference = "IPD-" + finish["id"]
            from app.core.tenant_context import current_hospital

            from tests.nrces_offline import check_document
            await owner.execute("UPDATE hospitals SET hfr_facility_id=$1 WHERE id=$2", token, hid)
            await owner.execute("UPDATE users SET registration_number=$1 WHERE id=$2", token, doctor_id)
            handle = f"synthetic-{token}@sbx"
            await owner.execute(
                "UPDATE patients SET abha_address=$1,abha_kyc_status='VERIFIED',abha_verified_at=now() WHERE id=$2",
                handle,
                pid,
            )
            await owner.execute(
                """
                INSERT INTO abdm_care_context_links(hospital_id,patient_id,abha_address,patient_reference,
                                                    care_context_ref,care_context_display,status,link_request_hip_id,link_request_mode)
                VALUES ($1,$2,$3,$4,$5,'Synthetic discharge','LINKED','LOCAL-HIP','SANDBOX')
            """,
                hid,
                pid,
                handle,
                pid,
                reference,
            )
            consent_id = "synthetic-" + token
            await owner.execute(
                """
                INSERT INTO abdm_consent_artefacts(hospital_id,consent_id,role,patient_abha,status,hi_types,
                    care_contexts,date_from,date_to,data_erase_at,signature_verified)
                VALUES ($1,$2,'HIP',$3,'GRANTED','["DischargeSummary"]',$4,now()-interval '1 day',
                    now()+interval '1 hour',now()+interval '1 day',true)
            """,
                hid,
                consent_id,
                handle,
                json.dumps([{"careContextReference": reference}]),
            )
            async with async_session_factory() as db:
                await db.execute(
                    text("SELECT set_config('app.current_hospital_id',:hid,true)"),
                    {"hid": str(hid)},
                )
                with pytest.raises(ABDMError):
                    await discharge_bundle(db, reference, "missing-consent")
                scope = current_hospital.set({"hospital_id": hid, "hip_id": "LOCAL-HIP", "abdm_env": "SANDBOX"})
                try:
                    with pytest.raises(ABDMError):
                        await discharge_bundle(db, reference, "missing-consent")
                    bundle = await discharge_bundle(db, reference, consent_id)
                    check_document(bundle)
                finally:
                    current_hospital.reset(scope)
            receiver = generate_ephemeral_keypair()
            encrypted, sender = encrypt_fhir_bundle(json.dumps(bundle), receiver.to_key_material())
            decoded = json.loads(decrypt_fhir_bundle(encrypted, sender.to_key_material(), receiver))
            assert (
                "Synthetic discharge"
                in decoded["entry"][0]["resource"]["section"][0]["text"]["div"]
            )
        finally:
            await owner.close()
