from secrets import token_urlsafe

import pytest
from app.core.config import Settings
from pydantic import ValidationError


@pytest.mark.parametrize("secret", [
    None,
    "",
    " " * 40,
    "too-short",
    "replace_with_a_secure_random_64_character_hex_secret_key",
    " CHANGE-ME_64_CHARACTER_HEX_JWT_SECRET_TOKEN ",
    "test_signing_key_for_development_only",
    "0123456789abcdef" * 4,
    "a" * 64,
])
def test_production_rejects_missing_or_placeholder_signing_key(monkeypatch, secret):
    monkeypatch.setenv("ENVIRONMENT", " PrOdUcTiOn ")
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:database-test-password@127.0.0.1/test")
    if secret is not None:
        monkeypatch.setenv("SECRET_KEY", secret)

    with pytest.raises(ValidationError, match="Production requires SECRET_KEY") as error:
        Settings(_env_file=None)

    assert "database-test-password" not in str(error.value)
    if secret and secret.strip():
        assert secret.strip() not in str(error.value)


def test_vercel_production_requires_signing_key_independently_of_app_environment(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)

    with pytest.raises(ValidationError, match="Production requires SECRET_KEY"):
        Settings(_env_file=None)


@pytest.mark.parametrize(("environment", "vercel_environment"), [
    ("production", "preview"),
    ("development", "production"),
])
def test_production_preserves_a_configured_signing_key(monkeypatch, environment, vercel_environment):
    key = token_urlsafe(32)
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.setenv("VERCEL_ENV", vercel_environment)
    monkeypatch.setenv("SECRET_KEY", key)

    assert Settings(_env_file=None).SECRET_KEY == key


def test_nonproduction_can_still_use_local_default(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.delenv("SECRET_KEY", raising=False)

    assert Settings(_env_file=None).SECRET_KEY == Settings.model_fields["SECRET_KEY"].default
