"""CDCI imports, tenant-local stock, and clinician-reviewed prescription templates."""

import hashlib
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import asyncpg
import pytest
from app.core.redis_state import get_redis
from app.main import app
from app.services import rx_catalog_service
from app.utils.fhir import build_medication_request
from httpx import ASGITransport, AsyncClient
from redis.exceptions import RedisError

from .test_billing_workflow import OWNER, call, invite, setup_visit, tenant

pytestmark = pytest.mark.skipif(not OWNER, reason="Requires the isolated PostgreSQL and Redis test instances")
SEARCH = "/api/v1/pharmacy/drugs/search"
SUGGEST = "/api/v1/clinical/diagnosis-suggestions"
RX = "/api/v1/clinical/prescriptions"


def test_cdci_sample_cli_is_idempotent():
    root = Path(__file__).resolve().parents[2]
    command = [sys.executable, "scripts/import_cdci_drugs.py", "--sample"]
    env = {**os.environ, "CDCI_DATABASE_URL": OWNER or ""}
    first = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=True)
    assert "Read 70 source rows" in first.stdout
    second = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=True)
    assert "inserted or updated 0 global concepts" in second.stdout


async def global_drug(conn, label, ingredient, code):
    return str(await conn.fetchval("""
        INSERT INTO public.drugs(hospital_id,name,generic_name,substance_name,strength,drug_type,
            snomed_ct_code,route_of_administration,cdci_type)
        VALUES(NULL,$1,$1,$2,'Test strength','TABLET',$3,'Oral','GENERIC') RETURNING id
    """, label, ingredient, code))


async def inventory(admin, drug, qty=7, expiry=None):
    return await call(admin, "POST", "/api/v1/pharmacy/inventory", {
        "drug_id": drug, "batch_number": uuid4().hex, "expiry_date": str(expiry or date.today() + timedelta(days=30)),
        "quantity_in_stock": qty, "unit_price": "10", "mrp": "12.00", "reorder_level": 5,
    }, 201)


async def test_fuzzy_stock_search_ranking_cache_and_tenant_boundaries(monkeypatch):
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as outsider,
    ):
        owner_id = await tenant(admin)
        await tenant(outsider)
        await call(admin, "PATCH", "/api/v1/tenants/settings", {"has_inhouse_pharmacy": True})
        label = uuid4().hex[:8] + " Synthmed"
        stock_drug = await call(admin, "POST", "/api/v1/pharmacy/drugs", {
            "name": label + " Plus", "generic_name": label, "drug_type": "TABLET", "strength": "Test",
        }, 201)
        shared = await asyncpg.connect(OWNER)
        try:
            code = str(uuid4().int)[:16]
            other_drug = await global_drug(shared, label, label, code)
            async with shared.transaction():
                await shared.execute("SET LOCAL ROLE hms_runtime")
                assert not await shared.fetchval("SELECT EXISTS (SELECT FROM drugs WHERE id=$1)", other_drug)
                assert not await shared.fetchval("SELECT EXISTS (SELECT FROM rx_catalog_candidates($1))", label)
            batch = await inventory(admin, stock_drug["id"])
            await inventory(admin, stock_drug["id"], qty=99, expiry=date.today() - timedelta(days=1))
            hospital = await shared.fetchval("SELECT hospital_id FROM users WHERE id=$1", owner_id)
            cache = await get_redis()
            term = label.lower().replace("synthmed", "synthmde")
            query = SEARCH + "?q=" + quote(term)
            key = f"rx:search:{hospital}:{hashlib.sha256(term.encode()).hexdigest()}:0"
            assert await cache.get(key) is None
            result = await call(admin, "GET", query)
            assert result[0]["id"] == stock_drug["id"]
            assert (result[0]["stock_status"], result[0]["available_qty"], result[0]["mrp"]) == ("IN_STOCK", 7, "12.00")
            assert 0 < await cache.ttl(key) <= 60
            first_value = await cache.get(key)

            await shared.execute("UPDATE drug_inventory SET quantity_in_stock=2 WHERE id=$1", batch["id"])
            cached = await call(admin, "GET", query)
            assert await cache.get(key) == first_value
            assert (cached[0]["stock_status"], cached[0]["available_qty"]) == ("LOW_STOCK", 2)
            await shared.execute("UPDATE drug_inventory SET quantity_in_stock=0 WHERE id=$1", batch["id"])
            assert await call(admin, "GET", query + "&in_stock_only=true") == []
            visible = await call(outsider, "GET", query)
            assert visible[0]["id"] == other_drug
            assert all(hit["id"] != stock_drug["id"] for hit in visible)
            assert visible[0]["available_qty"] == 0 and visible[0]["mrp"] is None
            await call(outsider, "POST", "/api/v1/pharmacy/inventory", {
                "drug_id": stock_drug["id"], "batch_number": "CROSS-TENANT-TEST",
                "expiry_date": str(date.today() + timedelta(days=30)), "quantity_in_stock": 1,
                "unit_price": 10, "mrp": 12,
            }, 404)
            exact = await call(outsider, "GET", SEARCH + "?q=" + code)
            assert exact[0]["id"] == other_drug
            assert await call(outsider, "GET", SEARCH + "?q=" + label[:2])

            class UnavailableCache:
                async def get(self, key):
                    raise RedisError("simulated outage")

                async def set(self, key, value, ex):
                    raise RedisError("simulated outage")

            async def unavailable():
                return UnavailableCache()

            monkeypatch.setattr(rx_catalog_service, "get_redis", unavailable)
            assert (await call(outsider, "GET", query))[0]["id"] == other_drug
        finally:
            await shared.close()


async def test_saved_regimens_signed_codes_and_global_dispensing():
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="https://test") as admin,
        AsyncClient(transport=transport, base_url="https://test") as doctor,
        AsyncClient(transport=transport, base_url="https://test") as second_doctor,
        AsyncClient(transport=transport, base_url="https://test") as outsider,
        AsyncClient(transport=transport, base_url="https://test") as pharmacist,
    ):
        await tenant(admin)
        await tenant(outsider)
        await call(admin, "PATCH", "/api/v1/tenants/settings", {"has_inhouse_pharmacy": True})
        clinician = await invite(admin, doctor, "DOCTOR")
        await invite(admin, second_doctor, "DOCTOR")
        await invite(admin, pharmacist, "PHARMACIST")
        patient, encounter = await setup_visit(admin, clinician)
        owner = await asyncpg.connect(OWNER)
        code = str(uuid4().int)[:16]
        try:
            drug = await global_drug(owner, "Synthetic export medicine", "Synthetic export medicine", code)
            batch = await inventory(admin, drug)
            template = {
                "icd10_code": "Z00.0", "diagnosis_name": "Synthetic test diagnosis",
                "items": [{"drug_id": drug, "default_dosage": "Synthetic dose", "default_frequency": "Test schedule",
                           "default_duration_days": 3, "route": "Oral"}],
            }
            await call(admin, "POST", SUGGEST, template, 201)
            personal_item = dict(template["items"][0], default_dosage="Personal synthetic dose")
            await call(doctor, "POST", SUGGEST, {**template, "items": [personal_item]}, 201)
            direct = await call(doctor, "GET", SUGGEST + "?icd10_code=z00.0")
            assert len(direct) == 1
            assert direct[0]["source"] == "PERSONAL"
            assert direct[0]["available_qty"] == 7 and direct[0]["default_dosage"] == "Personal synthetic dose"
            colleague = await call(second_doctor, "GET", SUGGEST + "?q=Synthetic%20test")
            assert len(colleague) == 1 and colleague[0]["source"] == "HOSPITAL"
            assert await call(outsider, "GET", SUGGEST + "?icd10_code=Z00.0") == []
            assert await call(doctor, "GET", SUGGEST + "?icd10_code=J06.9") == []

            rx = await call(doctor, "POST", RX, {"encounter_id": encounter["id"], "items": [{
                "drug_id": drug, "drug_name": "Untrusted alternate name", "snomed_ct_code": "forged",
                "dosage": "Synthetic dose", "frequency": "Test schedule", "duration_days": 3, "quantity": 3,
            }]}, 201)
            item = rx["items"][0]
            assert item["drug_name"] == "Synthetic export medicine" and item["snomed_ct_code"] == code
            signed = await call(doctor, "PUT", RX + "/" + rx["id"] + "/sign")
            assert signed["status"] == "SIGNED" and signed["items"][0]["snomed_ct_code"] == code
            assert await owner.fetchval("SELECT snomed_ct_code FROM prescription_items WHERE id=$1", item["id"]) == code
            concept = build_medication_request(item["id"], patient["id"], clinician["id"], encounter["id"],
                item["drug_name"], item["dosage"], item["frequency"], item["duration_days"], code)
            assert concept["medicationCodeableConcept"]["coding"] == [{
                "system": "http://snomed.info/sct", "code": code, "display": item["drug_name"],
            }]
            dispensing = await call(pharmacist, "POST", "/api/v1/pharmacy/dispense?patient_id=" + patient["id"], {
                "prescription_item_id": item["id"], "drug_inventory_id": batch["id"], "quantity": 1,
            })
            assert await owner.fetchval(
                "SELECT count(*) FROM bill_items WHERE ipd_source='dispensings' AND reference_id=$1", dispensing["id"],
            ) == 1
        finally:
            await owner.close()


async def test_strength_before_stock_limit_and_form():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as admin:
        await tenant(admin)
        await call(admin, "PATCH", "/api/v1/tenants/settings", {"has_inhouse_pharmacy": True})
        name = "Synth" + "".join(chr(97 + i % 26) for i in uuid4().bytes[:8])
        for strength in ("1 g", "500 mg/mL", "500 mg + 10 mg", "1500 mg", "0.500 mg", "500 mg"):
            drug = await call(admin, "POST", "/api/v1/pharmacy/drugs", {
                "name": name + " " + strength, "generic_name": name, "drug_type": "TABLET", "strength": strength,
            }, 201)
            if strength != "500 mg":
                await inventory(admin, drug["id"])
        liquid = await call(admin, "POST", "/api/v1/pharmacy/drugs", {
            "name": name + " 5 mg/5 mL oral syrup", "generic_name": name, "drug_type": "SYRUP",
            "strength": "5 mg + 5 mL",
        }, 201)
        liquid_hits = await call(admin, "GET", SEARCH + "?q=" + quote(name + " 5mg/5ml"))
        assert await call(admin, "GET", SEARCH + "?quick=true&q=" + quote(name + " 5mg/5ml")) == liquid_hits
        assert [(item["id"], item["strength"]) for item in liquid_hits] == [(liquid["id"], "5 mg/5 mL")]
        assert not await call(admin, "GET", SEARCH + "?q=" + quote(name + " 5mg"))
        url = SEARCH + "?limit=1&q=" + name
        assert (await call(admin, "GET", url))[0]["stock_status"] == "IN_STOCK"
        for term in ("500 mg", "500MG", "500 mg tablet", "500mg"):
            response = await admin.get(url + quote(" " + term))
            assert "no-store" in response.headers["cache-control"]
            assert [item["id"] for item in response.json()] == [drug["id"]]
        assert await call(admin, "GET", url + "%20500mg&in_stock_only=true") == []
        assert await call(admin, "GET", url + "%20650mg") == []
        await inventory(admin, drug["id"])
        assert (await call(admin, "GET", url + "%20500mg"))[0]["available_qty"] == 7
        await call(admin, "PATCH", "/api/v1/tenants/settings", {"has_inhouse_pharmacy": False})
        assert (await call(admin, "GET", url + "%20500mg"))[0]["stock_status"] == "EXTERNAL_RX"
