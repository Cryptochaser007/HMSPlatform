"""Exercise the actual HIP mounts while replacing only external I/O."""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from app.abdm import availability, callbacks
from app.abdm.client import ABDMClient
from app.abdm.config import ABDMMode, ABDMSettings
from app.abdm.fidelius import decrypt_fhir_bundle, generate_ephemeral_keypair
from app.core import database, redis_state
from app.main import app
from app.models.abdm import ABDMCareContextLink, ABDMConsentArtefact
from app.models.clinical import Prescription
from app.models.encounter import Encounter
from app.models.patient import Patient
from app.models.tenant import Hospital
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwk, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from tests.gateway_fixtures import CLAIMS, install_trust

from . import test_abdm_prescription_export

opd_rows = test_abdm_prescription_export.opd_rows

TRANSFER = "/api/v3/hip/health-information/request"
NOTIFY = "/api/v3/consent/request/hip/notify"
RECEIVER = "https://receiver.stub.invalid/data"
HIP = "STUB-HIP-A"


class ScopedDatabaseStub:
    def __init__(self, rows):
        self.rows = rows
        self.hospital = rows[Hospital][0]
        self.consents = {}
        self.scopes = []
        self.opened = 0
        self.linked = True
        self.ambiguous = False

    @asynccontextmanager
    async def begin(self):
        self.opened += 1
        selected = ""
        candidate = None
        changes = []
        db = AsyncMock(spec=AsyncSession)

        async def execute(statement, params=None):
            nonlocal selected, candidate
            sql = str(statement)
            if "app.current_hospital_id" in sql:
                assert params["admin"] == "false"
                selected = params["hid"]
                if selected:
                    self.scopes.append(selected)
                return
            if "app.abdm_callback_hip_id" in sql:
                assert selected == ""
                candidate = (params["hip_id"], params["mode"])
                return
            assert selected == "" and candidate is not None
            assert statement.column_descriptions[0]["entity"] is Hospital
            bound = statement.compile().params
            assert candidate == (bound["hip_id_1"], bound["abdm_env_1"])
            hospital = self.hospital
            matches = [{"hospital_id": hospital.id, "hip_id": HIP, "abdm_env": "SANDBOX",
                        "hiu_id": None, "hfr_facility_id": hospital.hfr_facility_id}]
            if self.ambiguous:
                matches.append(matches[0] | {"hospital_id": str(uuid4())})
            return Mock(mappings=Mock(return_value=Mock(all=Mock(return_value=matches if candidate == (HIP, "SANDBOX") else []))))

        def records(statement):
            assert selected == self.hospital.id, "Clinical query ran without the correct RLS scope"
            entity = statement.column_descriptions[0]["entity"]
            bound = statement.compile().params
            if entity is ABDMConsentArtefact:
                assert bound["hospital_id_1"] == selected
                consent = self.consents.get(bound["consent_id_1"])
                return [consent] if consent and consent.hospital_id == selected else []
            if entity is ABDMCareContextLink:
                assert bound["hospital_id_1"] == selected and bound["status_1"] == "LINKED"
                return self.rows[entity] if self.linked else []
            if entity is Prescription:
                times = [value for value in bound.values() if isinstance(value, datetime)]
                assert len(times) == 2
                return [rx for rx in self.rows[entity] if times[0] <= rx.signed_at <= times[1]]
            return self.rows.get(entity, [])

        async def commit():
            for row in changes:
                row.hospital_id = selected
                self.consents[row.consent_id] = row
            changes.clear()

        db.execute.side_effect = execute
        db.scalar.side_effect = lambda statement: next(iter(records(statement)), None)
        db.scalars.side_effect = lambda statement: Mock(all=Mock(return_value=records(statement)))
        db.add.side_effect = changes.append
        db.commit.side_effect = commit
        yield db


async def test_mounted_hip_callbacks_authenticate_scope_and_enforce_consent(monkeypatch, opd_rows):
    sign = install_trust(monkeypatch)
    # Receipt SQL is covered separately under the real restricted PostgreSQL role.
    monkeypatch.setattr("app.abdm.m4_evidence.require_exchange", AsyncMock())
    monkeypatch.setattr(callbacks, "reserve_delivery", AsyncMock(return_value=True))
    async def checkpoint(txn, step, fingerprint, send):
        await send()
    monkeypatch.setattr("app.abdm.m2_delivery.checkpoint", checkpoint)
    db = ScopedDatabaseStub(opd_rows)
    visit = opd_rows[Encounter][0]
    patient = opd_rows[Patient][0]
    now = datetime.now(UTC)
    start, end = visit.created_at - timedelta(days=1), visit.created_at + timedelta(days=1)
    region_settings = ABDMSettings(abdm_env=ABDMMode.SANDBOX, abdm_gateway_allowed_ips="127.0.0.1",
                                   abdm_webhook_secret="synthetic-consent-key")
    signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = signing.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    key = jwk.construct(signing.public_key(), algorithm="RS256").to_dict() | {"kid": "stub-key"}
    bearer = jwt.encode({**CLAIMS, "exp": int((now + timedelta(minutes=5)).timestamp())}, pem, algorithm="RS256",
                        headers={"kid": "stub-key"})
    recipient = generate_ephemeral_keypair()
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1234))
    cache = redis_state.InMemoryRedisFallback()
    outbound = AsyncMock(return_value={"status": "ACCEPTED"})

    async def reject_network(*args, **kwargs):
        pytest.fail("No real network I/O is allowed in this test")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_network)
    monkeypatch.setattr(availability, "get_settings", lambda: SimpleNamespace(ABDM_ENABLED=True))
    monkeypatch.setattr(callbacks, "get_abdm_settings", lambda: region_settings)
    monkeypatch.setattr(database, "async_session_factory", db)
    monkeypatch.setattr(redis_state, "get_redis", AsyncMock(return_value=cache))

    async with ABDMClient(region_settings) as gateway, httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        monkeypatch.setattr(callbacks.hip_service, "_client", gateway)
        monkeypatch.setattr(callbacks, "_gateway_callback_client", gateway)
        monkeypatch.setattr(gateway._adapter, "get_gateway_jwks", AsyncMock(return_value={"keys": [key]}))
        monkeypatch.setattr(gateway, "_make_request", outbound)
        monkeypatch.setattr(gateway, "record_transaction", AsyncMock())

        async def send(path, body, *, token=bearer, hip=HIP, signed=False):
            if signed and body["notification"].get("consentDetail"):
                body = {"notification": {**body["notification"], "signature": sign(body["notification"]["consentDetail"])}}
            raw = json.dumps(body).encode()
            headers = {"Content-Type": "application/json", "X-HIP-ID": hip}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            headers.update({"REQUEST-ID": str(uuid4()), "TIMESTAMP": now.isoformat()})
            return await http.post(path, content=raw, headers=headers)

        def request(consent_id, **extra):
            return {"transactionId": str(uuid4()), "hiRequest": {"consent": {"id": consent_id}, "dataPushUrl": RECEIVER,
                                  "dateRange": {"from": start.isoformat(), "to": end.isoformat()},
                                  "keyMaterial": recipient.to_key_material(), **extra}}

        assert (await send(TRANSFER, request("missing"), token="broken")).status_code == 401
        assert (await send(TRANSFER, request("missing"), token=None)).status_code == 401
        assert db.opened == 0
        assert (await send(TRANSFER, request("missing"), hip="UNKNOWN-HIP")).status_code == 403
        db.ambiguous = True
        assert (await send(TRANSFER, request("missing"))).status_code == 403
        db.ambiguous = False
        assert db.scopes == []

        detail = {"consentId": "synthetic-valid", "hiu": {"id": "STUB-HIU"}, "patient": {"id": patient.abha_address}, "hip": {"id": HIP}, "hiTypes": ["Prescription"],
                  "careContexts": [{"careContextReference": visit.id}], "permission": {
                      "dateRange": {"from": start.isoformat(), "to": end.isoformat()},
                      "dataEraseAt": (now + timedelta(days=1)).isoformat(),
                  }}
        grant = {"notification": {"consentId": "synthetic-valid", "status": "GRANTED", "consentDetail": detail}}
        assert (await send(NOTIFY, grant)).status_code == 401
        forged = {"notification": grant["notification"] | {"signature": sign(detail | {"consentId": "wrong"})}}
        assert (await send(NOTIFY, forged)).status_code == 401
        assert (await send(NOTIFY, {"notification": grant["notification"] | {
            "consentDetail": detail | {"hip": {"id": "STUB-HIP-B"}},
        }}, signed=True)).status_code == 403
        assert (await send(NOTIFY, {"notification": grant["notification"] | {
            "consentDetail": detail | {"careContexts": [{"careContextReference": ""}]},
        }}, signed=True)).status_code == 422
        assert db.consents == {}
        assert (await send(NOTIFY, grant, signed=True)).status_code == 200
        valid = db.consents["synthetic-valid"]
        assert valid.hospital_id == db.hospital.id and valid.signature_verified
        assert outbound.await_args.kwargs["headers"]["X-HIP-ID"] == HIP

        outbound.reset_mock()
        assert (await send(TRANSFER, request("synthetic-valid", dataPushUrl="https://wrong.invalid"))).status_code == 403
        outbound.assert_not_awaited()
        response = await send(TRANSFER, request("synthetic-valid"))
        assert response.status_code == 200, response.json()
        assert outbound.await_count == 4
        pushed = outbound.await_args_list[1].kwargs
        assert pushed["endpoint"] == RECEIVER
        assert len(pushed["data"]["entries"]) == 1
        assert pushed["data"]["pageCount"] == 2
        assert pushed["data"]["keyMaterial"] != outbound.await_args_list[2].kwargs["data"]["keyMaterial"]
        document = json.loads(decrypt_fhir_bundle(pushed["data"]["entries"][0]["content"], pushed["data"]["keyMaterial"], recipient))
        assert [r["resource"]["id"] for r in document["entry"] if r["resource"]["resourceType"] == "Patient"] == [patient.id]

        variants = {
            "foreign-hospital": {"hospital_id": str(uuid4())}, "revoked": {"status": "REVOKED"},
            "expired": {"data_erase_at": now - timedelta(days=1)}, "unverified": {"signature_verified": False},
            "wrong-role": {"role": "HIU"}, "wrong-hip": {"hip_id": "STUB-HIP-B"},
            "wrong-patient": {"patient_abha": "different@sbx"}, "missing-scope": {"care_contexts": []},
            "malformed-scope": {"hi_types": "Prescription"},
            "out-of-window": {"date_from": end, "date_to": end + timedelta(days=1)},
        }
        outbound.reset_mock()
        for name, values in variants.items():
            db.consents[name] = SimpleNamespace(**(vars(valid) | values))
            response = await send(TRANSFER, request(name))
            assert response.status_code == 403, (name, response.json())
        assert (await send(TRANSFER, request("missing"))).status_code == 403
        assert (await send(TRANSFER, request("synthetic-valid", dateRange={
            "from": (start - timedelta(days=1)).isoformat(), "to": end.isoformat(),
        }))).status_code == 403
        db.linked = False
        assert (await send(TRANSFER, request("synthetic-valid"))).status_code == 403
        outbound.assert_not_awaited()
        assert set(db.scopes) == {db.hospital.id}

        revoked = {"notification": {"consentId": "synthetic-valid", "status": "REVOKED"}}
        assert (await send(NOTIFY, revoked, signed=True)).status_code == 200
        assert valid.status == "REVOKED"
        outbound.reset_mock()
        assert (await send(NOTIFY, grant, signed=True)).status_code == 403
        outbound.assert_not_awaited()
