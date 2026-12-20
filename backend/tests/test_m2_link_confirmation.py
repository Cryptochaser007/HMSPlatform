"""Run the M2 ledger through the restricted database role and a stubbed gateway."""

import os
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from app.abdm import callbacks, care_context_linking
from app.abdm.client import ABDMClient, ABDMError, utc_timestamp_iso
from app.abdm.config import ABDMMode, ABDMSettings
from app.abdm.hip_service import HIPService
from app.core.tenant_context import current_hospital
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

M2_PATH = "/v3/link/on_carecontext"
TEST_DATABASE = "hms_m2_link_test"
TEST_PORT = os.environ.get("HMS_M2_TEST_POSTGRES_PORT")


@pytest.mark.parametrize("body", [
    {"status": "SUCCESS", "requestId": str(uuid4())},
    {"status": "ACCEPTED", "response": {"requestId": str(uuid4())}},
])
async def test_m2_callback_requires_a_correlated_final_outcome(body, monkeypatch):
    finish = AsyncMock()
    monkeypatch.setattr(callbacks, "finish_link_request", finish)
    app = FastAPI()
    app.include_router(callbacks.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.post(M2_PATH, json=body)).status_code == 422
    finish.assert_not_awaited()


async def test_m2_sandbox_tenant_cannot_dispatch_through_mock(monkeypatch):
    gateway = ABDMClient(ABDMSettings(_env_file=None, abdm_env=ABDMMode.MOCK))
    send = AsyncMock()
    monkeypatch.setattr(gateway, "_make_request", send)
    token = current_hospital.set({"hospital_id": str(uuid4()), "hip_id": "TEST-HIP", "abdm_env": "SANDBOX"})
    try:
        with pytest.raises(ABDMError) as failure:
            await HIPService(gateway).hip_add_care_contexts(
                patient_id=str(uuid4()), abha_address="synthetic@sbx", link_access_token="local-stub",
                care_contexts=[{"referenceNumber": str(uuid4())}],
            )
        assert failure.value.http_status == 503
        send.assert_not_awaited()
    finally:
        current_hospital.reset(token)
        await gateway.close()


@pytest.mark.skipif(not TEST_PORT, reason="Set HMS_M2_TEST_POSTGRES_PORT for a disposable local PostgreSQL instance")
async def test_m2_link_success_failure_and_replay(monkeypatch):
    # The test uses fixed synthetic credentials and an empty loopback database.
    owner = await asyncpg.connect(host="127.0.0.1", port=int(TEST_PORT or 0),
                                 user="postgres", password=os.environ.get("HMS_M2_TEST_OWNER_PASSWORD", "m2-test-owner"),
                                 database=TEST_DATABASE)
    project = Path(__file__).resolve().parents[2]
    compliance = (project / "migrations/002_abdm_v3_exit_compliance.sql").read_text(encoding="utf-8")
    ledger = compliance.split("CREATE TABLE IF NOT EXISTS abdm_care_context_links", 1)[1].split(";", 1)[0]
    migration = (project / "backend/migrations/011_abdm_hip_link_confirmation.sql").read_text(encoding="utf-8")
    settings = ABDMSettings(_env_file=None, abdm_env=ABDMMode.SANDBOX, abdm_gateway_allowed_ips="127.0.0.1")
    gateway = ABDMClient(settings)
    engine = create_async_engine(f"postgresql+asyncpg://m2_runtime:m2-test-runtime@127.0.0.1:{TEST_PORT}/{TEST_DATABASE}",
                                 hide_parameters=True)
    hospital_id, patient_id, other_hospital_id, other_patient_id = (str(uuid4()) for _ in range(4))
    abha_address = "synthetic@sbx"
    hip_id = "SYNTHETIC-HIP"
    success_visit, failed_visit, other_visit = (str(uuid4()) for _ in range(3))

    try:
        assert await owner.fetchval("SELECT to_regclass('public.abdm_care_context_links')") is None
        await owner.execute("CREATE TABLE patients (id uuid PRIMARY KEY, hospital_id uuid NOT NULL, UNIQUE (hospital_id, id))")
        await owner.execute(f"CREATE TABLE abdm_care_context_links{ledger};")
        await owner.execute("""
            ALTER TABLE abdm_care_context_links ADD COLUMN hospital_id uuid NOT NULL;
            ALTER TABLE abdm_care_context_links ADD FOREIGN KEY (hospital_id, patient_id)
                REFERENCES patients(hospital_id, id);
            CREATE FUNCTION hms_current_hospital_id() RETURNS uuid LANGUAGE sql STABLE AS
                $$ SELECT NULLIF(current_setting('app.current_hospital_id', true), '')::uuid $$;
            ALTER TABLE abdm_care_context_links ENABLE ROW LEVEL SECURITY;
            ALTER TABLE abdm_care_context_links FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON abdm_care_context_links
                USING (hospital_id = hms_current_hospital_id());
            CREATE ROLE m2_runtime LOGIN PASSWORD 'm2-test-runtime' NOSUPERUSER NOBYPASSRLS;
            GRANT SELECT, INSERT, UPDATE ON abdm_care_context_links TO m2_runtime;
        """)
        await owner.execute(migration)
        await owner.execute(migration)
        await owner.executemany("INSERT INTO patients VALUES ($1, $2)", [
            (patient_id, hospital_id), (other_patient_id, other_hospital_id),
        ])
        monkeypatch.setattr(care_context_linking, "async_session_factory", async_sessionmaker(engine))
        monkeypatch.setattr(callbacks, "get_abdm_settings", lambda: settings)
        monkeypatch.setattr(callbacks, "_gateway_callback_client", gateway)
        monkeypatch.setattr(gateway._adapter, "verify_gateway_jwt", AsyncMock(return_value={}))
        monkeypatch.setattr(gateway, "record_transaction", AsyncMock())

        async def row_for(visit):
            rows = await owner.fetch(
                "SELECT * FROM abdm_care_context_links WHERE care_context_ref=$1", visit,
            )
            assert len(rows) == 1
            return rows[0]

        async def accepted(*, data, headers, request_id, **_kwargs):
            # Prove the request was committed before dispatch, using a different connection.
            row = await row_for(data["patient"][0]["careContexts"][0]["referenceNumber"])
            assert (row["status"], row["linked_at"], row["link_ref_number"]) == ("PENDING", None, request_id)
            assert headers["X-HIP-ID"] == row["link_request_hip_id"]
            return 202, {"status": "ACCEPTED"}

        monkeypatch.setattr(gateway._adapter, "request", accepted)
        service = HIPService(gateway)

        async def submit(visit, hid=hospital_id, pid=patient_id, hip=hip_id):
            token = current_hospital.set({"hospital_id": hid, "hip_id": hip, "abdm_env": "SANDBOX"})
            try:
                result = await service.hip_add_care_contexts(
                    patient_id=pid, abha_address=abha_address, link_access_token="local-stub",
                    care_contexts=[{"referenceNumber": visit, "display": "Synthetic OPD visit"}],
                )
                assert result["status"] == "LINK_REQUESTED"
                return result["request_id"]
            finally:
                current_hospital.reset(token)

        success_id = await submit(success_visit)
        failed_id = await submit(failed_visit)
        await submit(other_visit, other_hospital_id, other_patient_id, "OTHER-HIP")
        app = FastAPI()
        app.include_router(callbacks.router, dependencies=[Depends(callbacks.verify_gateway_callback_request)])
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            confirmed = {"status": "SUCCESS", "abhaAddress": abha_address, "response": {"requestId": success_id}}
            headers = {"Authorization": "Bearer synthetic", "X-HIP-ID": hip_id,
                       "REQUEST-ID": str(uuid4()), "TIMESTAMP": utc_timestamp_iso()}
            assert (await http.post(M2_PATH, json=confirmed, headers={"X-HIP-ID": hip_id})).status_code == 401
            assert (await http.post(M2_PATH, json=confirmed, headers=headers | {"X-HIP-ID": "OTHER-HIP"})).is_success
            assert (await row_for(success_visit))["status"] == "PENDING"
            assert (await http.post(M2_PATH, json=confirmed, headers=headers)).is_success
            linked = await row_for(success_visit)
            assert linked["status"] == "LINKED" and linked["linked_at"] is not None
            assert (await http.post(M2_PATH, json=confirmed, headers=headers)).is_success
            assert await row_for(success_visit) == linked
            rejected = {"error": {"code": "ABDM-1027"}, "response": {"requestId": failed_id}}
            assert (await http.post(M2_PATH, json=rejected, headers=headers)).is_success
            failed = await row_for(failed_visit)
            assert (failed["status"], failed["linked_at"]) == ("FAILED", None)
            assert (await http.post(M2_PATH, json=rejected, headers=headers)).is_success
            assert await row_for(failed_visit) == failed
            assert await submit(failed_visit) != failed_id
            assert (await http.post(M2_PATH, json=rejected, headers=headers)).is_success
            assert (await row_for(failed_visit))["status"] == "PENDING"
            assert (await row_for(other_visit))["status"] == "PENDING"
    finally:
        await engine.dispose()
        await gateway.close()
        await owner.close()
