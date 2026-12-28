"""Mode-aware prescribing checks against PostgreSQL RLS and Redis."""

import asyncio
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

import asyncpg
import pytest
from app.main import app
from httpx import ASGITransport, AsyncClient

from .test_billing_workflow import OWNER, call, invite, setup_visit, tenant
from .test_drug_search_and_emr import global_drug

pytestmark = pytest.mark.skipif(not OWNER, reason="Requires isolated PostgreSQL and Redis")
CLINICAL = "/api/v1/clinical"
PRESCRIPTIONS = CLINICAL + "/prescriptions"
PHARMACY = "/api/v1/pharmacy"
SETTINGS = "/api/v1/tenants/settings"


async def test_clinic_mode_favorites_then_hospital_stock_ranking():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as doctor,
        AsyncClient(transport=transport, base_url="https://test") as colleague,
        AsyncClient(transport=transport, base_url="https://test") as pharmacist,
    ):
        await tenant(admin)
        await invite(admin, doctor, "DOCTOR")
        await invite(admin, colleague, "DOCTOR")
        await invite(admin, pharmacist, "PHARMACIST")
        conn = await asyncpg.connect(OWNER)
        try:
            title = uuid4().hex[:8] + " Pharmacymode"
            ordinary = await global_drug(conn, title, title, str(uuid4().int)[:16])
            favorite = await global_drug(conn, title + " Extended", title, str(uuid4().int)[:16])
            query = PHARMACY + "/drugs/search?include_metadata=true&q=" + quote(title)
            stock_only = query + "&in_stock_only=true"
            star = PHARMACY + f"/drugs/{favorite}/favorite"
            batch = {"drug_id": ordinary, "batch_number": "PILOT-TEST-ONE",
                     "expiry_date": str(date.today() + timedelta(days=30)), "quantity_in_stock": 20,
                     "unit_price": "10", "mrp": "12", "gst_percentage": "5"}
            assert (await call(doctor, "GET", "/api/v1/auth/me"))["has_inhouse_pharmacy"] is False
            await call(admin, "POST", PHARMACY + "/inventory/batch", batch, 409)
            await call(pharmacist, "POST", star, status=403)
            await call(doctor, "POST", star)
            await call(doctor, "POST", star)
            clinic = await call(doctor, "GET", stock_only)
            assert clinic["has_inhouse_pharmacy"] is False
            assert [hit["id"] for hit in clinic["items"][:2]] == [favorite, ordinary]
            assert all(hit["stock_status"] == "EXTERNAL_RX" for hit in clinic["items"])
            assert not any(hit["is_doctor_favorite"] for hit in (await call(colleague, "GET", query))["items"])
            await call(doctor, "PATCH", SETTINGS, {"has_inhouse_pharmacy": True}, 403)
            await call(admin, "PATCH", SETTINGS, {"has_inhouse_pharmacy": True})
            assert (await call(doctor, "GET", "/api/v1/auth/me"))["has_inhouse_pharmacy"] is True
            stocked = await call(pharmacist, "POST", PHARMACY + "/inventory/batch", batch, 201)
            await call(admin, "POST", PHARMACY + "/inventory/batch", batch, 409)
            hospital = await call(doctor, "GET", query)
            assert hospital["has_inhouse_pharmacy"] is True
            assert [(hit["id"], hit["stock_status"], hit["available_qty"]) for hit in hospital["items"][:2]] == [
                (ordinary, "IN_STOCK", 20), (favorite, "EXTERNAL_RX", 0),
            ]
            assert [hit["id"] for hit in (await call(doctor, "GET", stock_only))["items"]] == [ordinary]
            await conn.execute("UPDATE public.drug_inventory SET quantity_in_stock=2 WHERE id=$1", UUID(stocked["id"]))
            assert (await call(doctor, "GET", query))["items"][0]["stock_status"] == "LOW_STOCK"
            await call(doctor, "DELETE", star)
            assert not any(hit["is_doctor_favorite"] for hit in (await call(doctor, "GET", query))["items"])
        finally:
            await conn.close()


async def test_allergy_review_signed_repeat_and_print():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as doctor,
        AsyncClient(transport=transport, base_url="https://test") as outsider_admin,
        AsyncClient(transport=transport, base_url="https://test") as outsider_doctor,
    ):
        await tenant(admin)
        clinician = await invite(admin, doctor, "DOCTOR")
        await tenant(outsider_admin)
        await invite(outsider_admin, outsider_doctor, "DOCTOR")
        patient, visit = await setup_visit(admin, clinician)
        conn = await asyncpg.connect(OWNER)
        try:
            drug = await global_drug(conn, "Synthetic prescription brand", "Dummycycline", str(uuid4().int)[:16])
            await conn.execute("UPDATE public.patients SET allergies='[\"DUMMYCYCLINE\"]'::jsonb WHERE id=$1", UUID(patient["id"]))
            details = {"drug_id": drug, "drug_name": "Alternate submitted label"}
            check = {"encounter_id": visit["id"], "items": [details]}
            endpoint = PRESCRIPTIONS + "/check-allergies"
            await call(doctor, "POST", endpoint, {**check, "items": [details, details]}, 422)
            other = await global_drug(conn, "Second brand", "Dummycycline", str(uuid4().int)[:16])
            pair = [details, {**details, "drug_id": other}]
            review = await call(doctor, "POST", endpoint, {**check, "items": pair})
            assert len(review["overlaps"]) == 1
            allergy = await call(doctor, "POST", PRESCRIPTIONS + "/check-allergies", check)
            assert allergy["warnings"] == [{"drug_id": drug, "drug_name": "Synthetic prescription brand",
                                           "recorded_allergy": "DUMMYCYCLINE"}]
            await call(outsider_doctor, "POST", PRESCRIPTIONS + "/check-allergies", check, 404)
            payload = {"encounter_id": visit["id"], "items": [{
                **details, "dosage": "Synthetic dose", "frequency": "1-0-1", "duration_days": 5, "quantity": 10,
                "meal_timing": ["After Food", "With Water"], "instructions": "Synthetic instructions",
            }], "clinical_context": {"diagnosis": "Synthetic diagnosis <example>", "icd10_codes": ["Z00.0"],
                                     "follow_up_date": "2027-01-15", "vitals": {"pulse": 72}}}
            combined = {**payload, "items": [{**payload["items"][0], **item} for item in pair]}
            await call(doctor, "POST", PRESCRIPTIONS, {
                **payload, "items": [{**payload["items"][0], "dosage": "  "}]}, 422)
            complete = await call(doctor, "POST", endpoint, combined)
            assert complete["allergy_review"] != review["allergy_review"]
            changed = [{**combined["items"][0], "quantity": 11}, combined["items"][1]]
            revised = await call(doctor, "POST", endpoint, {**check, "items": changed})
            double = await call(doctor, "POST", PRESCRIPTIONS, combined, 201)
            await call(doctor, "PUT", PRESCRIPTIONS + "/" + double["id"] + "/sign",
                       {"allergy_review": revised["allergy_review"]}, 409)
            assert double["allergy_review"] == complete["allergy_review"]
            draft = await call(doctor, "POST", PRESCRIPTIONS, payload, 201)
            await call(doctor, "GET", PRESCRIPTIONS + "/" + draft["id"] + "/pdf", status=404)
            latest = f"{CLINICAL}/patients/{patient['id']}/last-prescription"
            await call(doctor, "GET", latest, status=404)
            sign = PRESCRIPTIONS + "/" + draft["id"] + "/sign"
            assert (await call(doctor, "PUT", sign, status=409))["detail"]["warnings"] == allergy["warnings"]
            validated = await call(doctor, "POST", endpoint, payload)
            signed = await call(doctor, "PUT", sign, {"allergy_review": validated["allergy_review"]})
            assert signed["signed_at"] and signed["status"] == "SIGNED"
            assert signed["items"][0]["meal_timing"] == ["After Food", "With Water"]
            await call(doctor, "POST", PRESCRIPTIONS, payload, 201)
            assert (await call(doctor, "GET", latest))["id"] == draft["id"]
            await call(outsider_doctor, "GET", latest, status=404)
            pdf_path = PRESCRIPTIONS + "/" + draft["id"] + "/pdf"
            for size in ("A4", "A5"):
                pdf = await call(doctor, "GET", pdf_path + f"?page_size={size}")
                assert pdf.content.startswith(b"%PDF-")
                assert {"private", "no-store"} <= set(pdf.headers["cache-control"].split(", "))
            await call(outsider_doctor, "GET", pdf_path, status=404)
            await call(doctor, "GET", pdf_path + "?page_size=Letter", status=422)
            snapshot = await conn.fetchval("SELECT clinical_context::text FROM prescriptions WHERE id=$1", UUID(draft["id"]))
            assert "Synthetic diagnosis" not in snapshot
            await call(doctor, "PUT", PRESCRIPTIONS + "/" + double["id"] + "/sign",
                       {"allergy_review": complete["allergy_review"], "overlap_reason": "Synthetic rationale"})
            saved = await conn.fetchval("SELECT clinical_context::text FROM prescriptions WHERE id=$1", UUID(double["id"]))
            assert "Synthetic rationale" not in saved and saved != snapshot
        finally:
            await conn.close()


async def test_seed_pilot_inventory_cli_is_idempotent():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as admin:
        await call(admin, "GET", "/health")
        identifier = await tenant(admin)
    conn = await asyncpg.connect(OWNER)
    try:
        hospital = await conn.fetchval("SELECT hospital_id FROM users WHERE id=$1", UUID(identifier))
        root = Path(__file__).resolve().parents[2]
        environment = {**os.environ, "PILOT_INVENTORY_DATABASE_URL": OWNER or "", "CDCI_DATABASE_URL": OWNER or ""}
        await asyncio.to_thread(subprocess.run, [sys.executable, "scripts/import_cdci_drugs.py", "--sample"],
                                cwd=root, env=environment, capture_output=True, text=True, check=True)
        command = [sys.executable, "scripts/seed_pilot_inventory.py", "--hospital-id", str(hospital)]
        first = await asyncio.to_thread(subprocess.run, command, cwd=root, env=environment,
                                        capture_output=True, text=True, check=True)
        second = await asyncio.to_thread(subprocess.run, command, cwd=root, env=environment,
                                         capture_output=True, text=True, check=True)
        assert "New synthetic inventory batches: 25" in first.stdout
        assert "New synthetic inventory batches: 0" in second.stdout
        assert await conn.fetchval("SELECT has_inhouse_pharmacy FROM hospitals WHERE id=$1", hospital) is True
        assert await conn.fetchval("""
            SELECT count(*) FROM drug_inventory WHERE hospital_id=$1 AND batch_number LIKE 'PILOT-009-%'
        """, hospital) == 25
    finally:
        await conn.close()
