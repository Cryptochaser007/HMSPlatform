"""
Async SQLAlchemy engine, session factory, and declarative Base with
common columns (id, created_at, updated_at, is_deleted).
"""

import logging
import os
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from uuid import UUID as UUIDValue
from uuid import uuid4

from fastapi import HTTPException, Request
from sqlalchemy import Boolean, DateTime, ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

settings = get_settings()

# Supabase / PgBouncer compatibility: disable prepared statement caching
# to prevent DuplicatePreparedStatementError in transaction pooling mode
connect_args = {
    "statement_cache_size": 0,
}

if os.environ.get("VERCEL") == "1":
    # Serverless runtime: avoid exhausting connection pools and handle PgBouncer
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=settings.DEBUG,
        hide_parameters=True,
        poolclass=NullPool,
        connect_args=connect_args,
    )
else:
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=settings.DEBUG,
        hide_parameters=True,
        pool_size=20,
        max_overflow=10,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args=connect_args,
    )

async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    """Custom declarative base with common columns for every table."""

    id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        default=lambda: str(uuid4()),
        server_default=text("gen_random_uuid()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("NOW()"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=text("NOW()"),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("FALSE"),
        nullable=False,
    )


class TenantOwned:
    """Ownership defaults come from the current PostgreSQL transaction."""
    hospital_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("hospitals.id"), nullable=False,
        server_default=text("hms_current_hospital_id()"),
    )


async def require_rls_runtime_role(session: AsyncSession) -> None:
    if settings.ENVIRONMENT.lower() == "production":
        bypass = (await session.execute(text(
            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
        ))).scalar_one()
        if bypass:
            raise HTTPException(status_code=503, detail="Database runtime role must enforce row-level security")


async def set_db_scope(session: AsyncSession, hospital_id: str, is_superadmin: str = "false") -> None:
    await session.execute(text(
        "SELECT set_config('app.current_hospital_id', :hid, true), "
        "set_config('app.hospital_id', :hid, true), "
        "set_config('app.is_superadmin', :admin, true), "
        "set_config('app.login_email', '', true)"
    ), {"hid": hospital_id, "admin": is_superadmin})


async def get_db(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields an async database session."""
    async with async_session_factory() as session:
        from app.core.tenant_context import current_hospital
        context_token = current_hospital.set(None)
        try:
            await require_rls_runtime_role(session)
            token = request.cookies.get("access_token", "")
            authorization = request.headers.get("authorization", "")
            if authorization.lower().startswith("bearer "):
                token = authorization[7:].strip()
            hospital_id = ""
            is_superadmin = "false"
            if token:
                from app.core.security import decode_token
                try:
                    claims = decode_token(token)
                    if claims.get("type") != "access":
                        raise ValueError("Access token required")
                    hospital_id = str(UUIDValue(claims["hospital_id"]))
                    is_superadmin = "true" if claims.get("role") == "SUPER_ADMIN" else "false"
                except Exception as exc:
                    if request.url.path.endswith(("/auth/login", "/auth/refresh", "/tenants/register")):
                        hospital_id = ""
                    else:
                        raise HTTPException(status_code=401, detail="Session expired") from exc
            await set_db_scope(session, hospital_id, is_superadmin)
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            current_hospital.reset(context_token)
            await session.close()


async def check_db_health() -> dict:
    """Run a lightweight query to verify database connectivity and schema readiness."""
    db_host = engine.url.host or "unknown"
    try:
        async with async_session_factory() as session:
            result = await session.execute(text("SELECT 1"))
            result.scalar_one()

            # Check if users table exists
            table_check = await session.execute(
                text("SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_name = 'users')")
            )
            has_tables = bool(table_check.scalar_one())

            # Check user count if table exists
            user_count = 0
            if has_tables:
                count_check = await session.execute(text("SELECT count(*) FROM users"))
                user_count = int(count_check.scalar_one() or 0)

        return {
            "status": "healthy",
            "database": "connected",
            "database_host": db_host,
            "tables_initialized": has_tables,
            "users_count": user_count,
        }
    except Exception as exc:
        logging.getLogger(__name__).exception("Operation failed at an application boundary", exc_info=False)
        return {"status": "unhealthy", "database": str(exc), "database_host": db_host}
