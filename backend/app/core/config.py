"""
Application configuration using Pydantic BaseSettings.
Loads values from environment variables and .env file.
"""

import json
import logging
import os
import re
from functools import lru_cache
from typing import Any, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    # ── Application ──────────────────────────────────────────────────────
    STAFF_EMAIL_CHANGES: bool = False
    BREVO_API_KEY: str = Field(default="", repr=False)
    BREVO_SENDER_EMAIL: str = ""
    APP_NAME: str = "HMS Platform"
    VERSION: str = "1.0.0"
    DEBUG: bool = False
    ENVIRONMENT: str = "development"
    OPD_WAIT_TARGET_MINUTES: int = Field(default=30, ge=1, le=1440)

    # ── Database ─────────────────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+asyncpg://hms:hms_secret@localhost:5432/hms_db"

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: Any) -> str:
        """Ensure DATABASE_URL uses the asyncpg driver prefix."""
        # Fallback to standard cloud Postgres environment variables if default was used
        if not v or v == "postgresql+asyncpg://hms:hms_secret@localhost:5432/hms_db":
            fallback = os.environ.get("POSTGRES_URL") or os.environ.get("POSTGRES_PRISMA_URL") or os.environ.get("POSTGRES_URL_NON_POOLING")
            if fallback:
                v = fallback
        if isinstance(v, str):
            if v.startswith("postgres://"):
                return v.replace("postgres://", "postgresql+asyncpg://", 1)
            if v.startswith("postgresql://") and not v.startswith("postgresql+asyncpg://"):
                return v.replace("postgresql://", "postgresql+asyncpg://", 1)
        return v

    # ── Redis ────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── Authentication / JWT ─────────────────────────────────────────────
    SECRET_KEY: str = "CHANGE_ME_IN_PRODUCTION_USE_OPENSSL_RAND_HEX_64"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 10080  # 7 days

    # ── Field-level encryption ─────────────────────────────────────────
    ENCRYPTION_KEY: str = "CHANGE_ME_GENERATE_WITH_Fernet.generate_key"
    ENCRYPTION_MASTER_KEY: str = ""
    CLOUD_PROVIDER: str = "SUPABASE_FREE"

    # ── ABDM Integration ─────────────────────────────────────────────────
    ABDM_ENABLED: bool = False
    ABDM_BASE_URL: str = "https://dev.abdm.gov.in/gateway"
    ABDM_CLIENT_ID: str = ""
    ABDM_CLIENT_SECRET: str = ""

    # ── CORS ─────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[str] | str = ["http://localhost:3000", "http://localhost:8000"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        """Accept comma-separated string, JSON list, or python list for CORS origins."""
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                try:
                    return json.loads(v)
                except Exception:
                    logging.getLogger(__name__).exception("Operation failed at an application boundary", exc_info=False)
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        if isinstance(v, (list, tuple, set)):
            return [str(origin).strip() for origin in v if str(origin).strip()]
        return []

    # ── Logging ──────────────────────────────────────────────────────────
    LOG_LEVEL: str = "INFO"

    @model_validator(mode="after")
    def require_production_signing_key(self) -> Self:
        environments = (self.ENVIRONMENT, os.getenv("VERCEL_ENV", ""))
        if all(value.strip().casefold() != "production" for value in environments):
            return self

        key = self.SECRET_KEY.strip()
        normalized = re.sub(r"[^a-z0-9]", "", key.casefold())
        placeholder = normalized.startswith((
            "changeme", "replace", "placeholder", "example", "dummy", "insert",
            "your", "setme", "testsecret", "testsigning", "devsecret", "development",
            "localdev", "defaultsecret", "secretkey", "jwtsecret", "generate",
        ))
        if len(key.encode("utf-8")) < 32 or placeholder or re.fullmatch(r"(.{1,16})\1+", key):
            raise ValueError("Production requires SECRET_KEY to be a unique signing key of at least 32 bytes")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (reads .env once)."""
    return Settings()
