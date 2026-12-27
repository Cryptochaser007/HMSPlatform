from fastapi import HTTPException
from sqlalchemy import text

from app.core.rbac import Role


async def access(db, actor, required=None):
    if actor["role"] != Role.FRONT_DESK:
        raise HTTPException(403, "Front Desk only")
    row = (
        (
            await db.execute(
                text("""
        SELECT desk_collect,desk_print FROM public.users
        WHERE hospital_id=:hid AND id=:uid AND role='FRONT_DESK'
          AND is_active AND NOT is_deleted FOR SHARE
    """),
                {"hid": actor["hospital_id"], "uid": actor["user_id"]},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None or (required and not row[required]):
        raise HTTPException(403, "Cashier permission required")
    return dict(row)
