import re
from uuid import uuid4

import httpx
import pytest
from app.core.config import get_settings
from app.main import app
from httpx import ASGITransport, AsyncClient

from .test_billing_workflow import PASSWORD, call, invite, sign_in, tenant


@pytest.mark.asyncio
async def test_staff_security_history(monkeypatch):
    def client():
        return AsyncClient(transport=ASGITransport(app=app), base_url="https://test")

    async with client() as admin, client() as desk, client() as other:
        await tenant(admin)
        await tenant(other)
        member = await invite(admin, desk, "FRONT_DESK")
        root = "/api/v1/staff/" + member["id"]
        activity = root + "/activity"
        await call(other, "GET", activity, status=404)
        await call(desk, "GET", activity, status=403)
        await call(other, "PUT", root + "/account", {"action": "revoke"}, 404)
        await call(desk, "PUT", root + "/account", {"action": "revoke"}, 403)
        await call(admin, "PUT", root + "/account", {"action": "revoke"})
        await call(desk, "GET", "/api/v1/auth/me", status=401)
        history = await call(admin, "GET", activity)
        assert history["items"][0]["label"] == "Sessions ended"
        assert any(r["label"] == "Signed in" for r in history["items"])
        assert set(history["items"][0]) == {"at", "actor", "label", "detail"}
        assert not (await call(admin, "GET", activity + "?page=2"))["items"]
        cfg = get_settings()
        address = uuid4().hex + "@example.org"
        payload = {"email": address, "password": PASSWORD}
        url = root + "/email"
        monkeypatch.setattr(cfg, "STAFF_EMAIL_CHANGES", False)
        await call(admin, "PUT", url, payload, 503)
        monkeypatch.setattr(cfg, "STAFF_EMAIL_CHANGES", True)
        monkeypatch.setattr(cfg, "BREVO_SENDER_EMAIL", "test@example.org")
        monkeypatch.setattr(cfg, "BREVO_API_KEY", "synthetic")
        codes: list[str] = []
        original = httpx.AsyncClient.post

        async def intercept(self, endpoint, **kwargs):
            if endpoint != "https://api.brevo.com/v3/smtp/email":
                return await original(self, endpoint, **kwargs)
            assert kwargs["json"]["to"] == [{"email": address}]
            codes.append(re.findall(r"[0-9]{6}", kwargs["json"]["textContent"])[0])
            return httpx.Response(201, request=httpx.Request("POST", endpoint))

        monkeypatch.setattr(httpx.AsyncClient, "post", intercept)
        await call(admin, "PUT", url, dict(payload, password="bad"), 403)
        await call(admin, "PUT", url, payload)
        await call(admin, "PUT", url, payload, 429)
        await call(admin, "PUT", url, dict(payload, code=codes[0], email="another@example.org"), 400)
        await call(admin, "PUT", url, dict(payload, code=codes[0]))
        await call(admin, "PUT", url, dict(payload, code=codes[0]), 409)
        await sign_in(desk, address, PASSWORD)
        history = await call(admin, "GET", activity)
        assert any(r["label"] == "Login email verified and changed" for r in history["items"])
        assert address not in str(history) and PASSWORD not in str(history)
