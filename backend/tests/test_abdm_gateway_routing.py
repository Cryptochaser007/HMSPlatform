"""Verify live adapter selection and callback authentication with no external services."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app.abdm import callbacks
from app.abdm.client import ABDMClient, ABDMError, LiveABDMAdapter, utc_timestamp_iso
from app.abdm.config import ABDMMode, ABDMSettings
from app.core import redis_state
from app.core.tenant_context import current_hospital
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from jose import jwk, jwt

from tests.gateway_fixtures import CLAIMS, install_trust


def gateway_settings(mode: ABDMMode, host: str | None = None) -> ABDMSettings:
    return ABDMSettings(  # type: ignore[call-arg]  # Pydantic accepts _env_file at runtime.
        _env_file=None, abdm_env=mode, abdm_gateway_url=f"https://{host or mode.value.lower()}.invalid",
        abdm_client_id="synthetic-client", abdm_client_secret="synthetic-secret",
        abdm_gateway_allowed_ips="127.0.0.1",
    )


@pytest.fixture(autouse=True)
def block_outbound_http(monkeypatch):
    async def deny(*args, **kwargs):
        pytest.fail("A stubbed test attempted a real HTTP request")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)


@pytest.mark.parametrize(("host_mode", "tenant_mode", "routed_mode"), [
    (ABDMMode.SANDBOX, ABDMMode.SANDBOX, ABDMMode.SANDBOX),
    (ABDMMode.PRODUCTION, ABDMMode.PRODUCTION, ABDMMode.PRODUCTION),
    (ABDMMode.SANDBOX, ABDMMode.MOCK, ABDMMode.MOCK),
    (ABDMMode.MOCK, ABDMMode.SANDBOX, None),
    (ABDMMode.PRODUCTION, ABDMMode.SANDBOX, None),
    (ABDMMode.SANDBOX, ABDMMode.PRODUCTION, None),
])
async def test_tenant_token_and_request_use_the_same_adapter(host_mode, tenant_mode, routed_mode, monkeypatch):
    settings = gateway_settings(host_mode)
    requests: list[str] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        assert request.url.host == f"{host_mode.value.lower()}.invalid"
        requests.append(request.url.path)
        if str(request.url) == settings.token_url:
            return httpx.Response(200, json={"accessToken": "stub-session"})
        assert request.headers["Authorization"] == "Bearer stub-session"
        return httpx.Response(202, json={"abdm_mode": host_mode.value})

    async with ABDMClient(settings) as client:
        monkeypatch.setattr(client, "record_transaction", AsyncMock())
        if isinstance(client._adapter, LiveABDMAdapter):
            await client._adapter._http.aclose()
            client._adapter._http = httpx.AsyncClient(transport=httpx.MockTransport(gateway))
        context = current_hospital.set({"hospital_id": str(uuid4()), "abdm_env": tenant_mode.value})
        try:
            if routed_mode is None:
                with pytest.raises(ABDMError) as token_error:
                    await client.get_access_token()
                with pytest.raises(ABDMError) as request_error:
                    await client._make_request("POST", "/stub-probe", require_auth=False)
                assert token_error.value.http_status == request_error.value.http_status == 503
                assert requests == []
                return

            token = await client.get_access_token()
            response = await client._make_request("POST", "/stub-probe")
            assert response["abdm_mode"] == routed_mode.value
            if routed_mode == ABDMMode.MOCK:
                assert token == "mock-abdm-v3-session-token"
                assert requests == []
            else:
                assert token == "stub-session"
                assert requests == [httpx.URL(settings.token_url).path, "/stub-probe"]
        finally:
            current_hospital.reset(context)


async def test_callback_authentication_rejects_invalid_jwts(monkeypatch):
    settings = gateway_settings(ABDMMode.SANDBOX)
    install_trust(monkeypatch)
    signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwks = {"keys": [jwk.construct(signing_key.public_key(), algorithm="RS256").to_dict() | {"kid": "stub-key"}]}
    expires = int(datetime.now(UTC).timestamp())

    def signed(key, expiry, kid="stub-key"):
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        return jwt.encode({**CLAIMS, "exp": expiry}, pem, algorithm="RS256", headers={"kid": kid})

    finish = AsyncMock()
    app = FastAPI()
    app.include_router(callbacks.router, dependencies=[Depends(callbacks.verify_gateway_callback_request)])
    body = {"response": {"requestId": str(uuid4())}, "status": "SUCCESS"}
    async with ABDMClient(settings) as client:
        monkeypatch.setattr(callbacks, "get_abdm_settings", lambda: settings)
        monkeypatch.setattr(callbacks, "_gateway_callback_client", client)
        monkeypatch.setattr(callbacks, "finish_link_request", finish)
        load_keys = AsyncMock(return_value=jwks)
        monkeypatch.setattr(client._adapter, "get_gateway_jwks", load_keys)

        async def send(token, ip="127.0.0.1"):
            headers = {"X-HIP-ID": "SYNTHETIC-HIP", "REQUEST-ID": str(uuid4()), "TIMESTAMP": utc_timestamp_iso()}
            if token is not None:
                headers["Authorization"] = f"Bearer {token}"
            transport = httpx.ASGITransport(app=app, client=(ip, 1234))
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                return await http.post("/v3/link/on_carecontext", json=body, headers=headers)

        valid = signed(signing_key, expires + 300)
        assert (await send(valid, ip="192.0.2.70")).status_code == 403
        for invalid in (None, "", "malformed", signed(wrong_key, expires + 300),
                        signed(signing_key, expires - 300), signed(signing_key, expires + 300, "unknown")):
            rejected = await send(invalid)
            assert rejected.status_code == 401
            assert rejected.headers["WWW-Authenticate"] == "Bearer"
        finish.assert_not_awaited()
        assert (await send(valid)).status_code == 200
        finish.assert_awaited_once_with(body["response"]["requestId"], "SYNTHETIC-HIP", "SANDBOX",
                                        succeeded=True, abha_address=None)
        load_keys.side_effect = ABDMError("Signing keys unavailable", "ABDM-JWKS", 503)
        assert (await send(valid)).status_code == 503
        assert finish.await_count == 1


async def test_callback_jwks_cache_isolated_by_mode_and_gateway(monkeypatch):
    cache: dict[str, dict] = {}
    monkeypatch.setattr(redis_state, "get_json", AsyncMock(side_effect=cache.get))
    monkeypatch.setattr(redis_state, "put_json", AsyncMock(side_effect=lambda k, v, ttl: cache.update({k: v})))

    for mode, host in ((ABDMMode.SANDBOX, "shared"), (ABDMMode.PRODUCTION, "shared"),
                       (ABDMMode.SANDBOX, "another")):
        expected = {"keys": [{"kid": f"{mode.value}-{host}"}]}
        adapter = LiveABDMAdapter(gateway_settings(mode, host))
        await adapter.close()
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request, document=expected: httpx.Response(200, json=document),
        )) as http:
            adapter._http = http
            assert await adapter.get_gateway_jwks() == expected

    assert len(cache) == 3
