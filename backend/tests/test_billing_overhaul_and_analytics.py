import asyncio
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import asyncpg
import pytest
from app.main import app
from app.services.finance import IST, document_label, totals
from httpx import ASGITransport, AsyncClient

from tests.test_billing_workflow import BILLING, OWNER, call, invite, tenant


def test_refund_mode_and_legacy_number():
    r = totals([{"mode": "CASH", "received": Decimal(300), "refunded": Decimal(90)}])
    assert r["net_collections"] == 210 and r["modes"][0]["percentage"] == 100
    uid = str(uuid4())
    assert uid not in document_label("BILL-" + uid)


@pytest.mark.skipif(not OWNER, reason="Isolated database required")
async def test_billing_reports():
    def client():
        return AsyncClient(transport=ASGITransport(app=app), base_url="https://test")

    day = datetime.now(IST).date()
    dates = f"date_from={day}&date_to={day}"
    finance = BILLING + "/analytics/summary?" + dates
    async with client() as admin:
        admin_id = await tenant(admin)
        settings = BILLING + "/numbering"
        prefixes = {"invoice_prefix": "shc", "receipt_prefix": "shc-rcp"}
        defaults = {"invoice_prefix": "INV", "receipt_prefix": "RCP"}
        assert await call(admin, "GET", settings) == defaults
        assert (await admin.put(settings, json={**prefixes, "invoice_prefix": "ABCD"})).status_code == 422
        for role in ["FRONT_DESK", "DOCTOR", "BILLING_CLERK"]:
            async with client() as member:
                await invite(admin, member, role)
                assert (await member.get(settings)).status_code == 403
                assert (await member.put(settings, json=prefixes)).status_code == 403
                assert (await member.get(BILLING + "/bills")).status_code == (
                    200 if role == "BILLING_CLERK" else 403
                )
                assert (await member.get(finance)).status_code == 403
        patient = await call(
            admin,
            "POST",
            "/api/v1/patients/",
            {
                "first_name": "Synthetic",
                "last_name": "Finance",
                "gender": "MALE",
                "date_of_birth": "1990-01-01",
                "phone": "9990001100",
                "state": "Maharashtra",
                "district": "Mumbai",
                "privacy_consent": True,
            },
            201,
        )
        for n in (1, 2):
            if n == 2:
                assert await call(admin, "PUT", settings, prefixes) == {
                    "invoice_prefix": "SHC", "receipt_prefix": "SHC-RCP"
                }
            bill = await call(
                admin,
                "POST",
                BILLING + "/bills",
                {
                    "patient_id": patient["id"],
                    "bill_type": "PROCEDURE",
                    "reference_id": str(uuid4()),
                    "items": [
                        {
                            "item_type": "OTHER",
                            "description": "Visit",
                            "quantity": 1,
                            "unit_price": 100,
                            "reference_id": str(uuid4()),
                        }
                    ],
                },
                201,
            )
            assert bill["bill_number"] == f"{'INV' if n == 1 else 'SHC'}-{day:%Y%m%d}-{n:04}"
        path = BILLING + "/bills/" + bill["id"]
        payment = await call(
            admin,
            "POST",
            path + "/payments",
            {"amount": 40, "payment_method": "CASH", "payment_id": str(uuid4())},
            201,
        )
        assert payment["receipt_number"] == f"SHC-RCP-{day:%Y%m%d}-0001"
        assert (await call(admin, "GET", BILLING + "/bills?date_to=2000-01-01"))["total"] == 0
        assert (await call(admin, "GET", BILLING + "/bills?search=" + payment["receipt_number"]))[
            "total"
        ] == 1
        assert (await call(admin, "GET", BILLING + "/receipts?payment_method=CASH&" + dates))[
            "total"
        ] == 1
        assert (
            payment["receipt_number"]
            in (await call(admin, "GET", BILLING + "/export/csv?kind=receipts")).text
        )
        assert (await call(admin, "GET", BILLING + "/eod-summary?date=" + str(day)))[
            "net_collections"
        ] == 40
        found = await call(admin, "GET", BILLING + "/receipts?search=Synthetic%20Finance")
        assert found["total"] == 1
        assert (
            Decimal((await call(admin, "GET", BILLING + "/summary?" + dates))["total_pending"])
            == 160
        )
        assert (await call(admin, "GET", BILLING + "/bills?payment_method=CASH&" + dates))[
            "total"
        ] == 1
        due = await call(admin, "GET", BILLING + "/bills?payment_status=OUTSTANDING&" + dates)
        assert due["total"] == 2
        assert sum(Decimal(row["balance_due"]) for row in due["items"]) == 160
        assert {row["payment_status"] for row in due["items"]} == {"PARTIAL", "PENDING"}
        metrics = await call(admin, "GET", finance)
        assert (
            metrics["gross_billed"] == 200
            and metrics["pending_receivables"] == 160
            and metrics["collection_rate"] == 20
        )
        pdf = (await call(admin, "GET", path + "/pdf")).content
        assert pdf.startswith(b"%PDF-") and bill["id"].encode() not in pdf

        owner = await asyncpg.connect(OWNER, statement_cache_size=0)
        try:
            hospital = str(
                await owner.fetchval("SELECT hospital_id FROM users WHERE id=$1", admin_id)
            )
        finally:
            await owner.close()

        await call(admin, "PUT", settings, defaults)
        assert (await call(admin, "GET", BILLING + "/bills?search=" + bill["bill_number"]))["total"] == 1

        async def issue():
            conn = await asyncpg.connect(OWNER, statement_cache_size=0)
            try:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE hms_runtime")
                    await conn.execute(
                        "SELECT set_config('app.current_hospital_id',$1,true)", hospital
                    )
                    return await conn.fetchval("SELECT public.hms_billing_number('INV')")
            finally:
                await conn.close()

        assert sorted(await asyncio.gather(*(issue() for _ in range(4)))) == [
            f"INV-{day:%Y%m%d}-{i:04}" for i in range(3, 7)
        ]
        async with client() as other:
            await tenant(other)
            assert (await call(other, "GET", finance))["gross_billed"] == 0
            assert (await call(other, "GET", BILLING + "/receipts"))["total"] == 0
