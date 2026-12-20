"""Durable state for HIP-initiated care-context link requests."""

from datetime import UTC, datetime

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm.client import ABDMError
from app.core.database import async_session_factory
from app.models.abdm import ABDMCareContextLink as Link


async def _set_link_tenant(db: AsyncSession, hospital_id: str) -> None:
    await db.execute(text(
        "SELECT set_config('app.current_hospital_id', :hospital_id, true), "
        "set_config('app.hospital_id', :hospital_id, true), "
        "set_config('app.is_superadmin', 'false', true)"
    ), {"hospital_id": hospital_id})


async def stage_link_request(
    *, hospital_id: str, patient_id: str, abha_address: str,
    request_id: str, hip_id: str, mode: str, care_contexts: list[dict[str, str]],
) -> None:
    insert_link = insert(Link).values([
        {
            "hospital_id": hospital_id,
            "patient_id": patient_id,
            "patient_reference": patient_id,
            "abha_address": abha_address,
            "care_context_ref": context["referenceNumber"],
            "care_context_display": context.get("display", "Clinical Visit"),
            "link_ref_number": request_id,
            "link_request_hip_id": hip_id,
            "link_request_mode": mode,
            "auth_mode": "DIRECT",
            "linking_type": "HIP_INITIATED",
            "status": "PENDING",
        }
        for context in care_contexts
    ])
    # A new request may retry a failed link for the same patient and hospital.
    # An in-flight or confirmed request must retain its original correlation ID.
    stage = insert_link.on_conflict_do_update(
        index_elements=[Link.abha_address, Link.care_context_ref],
        set_={
            "link_ref_number": insert_link.excluded.link_ref_number,
            "link_request_hip_id": insert_link.excluded.link_request_hip_id,
            "link_request_mode": insert_link.excluded.link_request_mode,
            "status": "PENDING",
            "linked_at": None,
            "updated_at": datetime.now(UTC),
        },
        where=(Link.hospital_id == hospital_id) & (Link.patient_id == patient_id)
        & (Link.linking_type == "HIP_INITIATED") & (Link.status == "FAILED")
        & Link.is_deleted.is_(False),
    ).returning(Link.id)

    # Commit before sending the request so even an immediate callback can resolve it.
    async with async_session_factory.begin() as db:
        await _set_link_tenant(db, hospital_id)
        staged = (await db.scalars(stage)).all()
        if len(staged) != len(care_contexts):
            raise ABDMError("A care context already has a link request", http_status=409)


async def finish_link_request(
    request_id: str, hip_id: str, mode: str, *, succeeded: bool, abha_address: str | None = None,
) -> None:
    matches = (
        Link.link_ref_number == request_id,
        Link.link_request_hip_id == hip_id,
        Link.link_request_mode == mode,
        Link.linking_type == "HIP_INITIATED",
        Link.is_deleted.is_(False),
    )
    async with async_session_factory.begin() as db:
        await _set_link_tenant(db, "")
        await db.execute(text(
            "SELECT set_config('app.abdm_link_request_id', :request_id, true), "
            "set_config('app.abdm_link_hip_id', :hip_id, true), "
            "set_config('app.abdm_link_mode', :mode, true)"
        ), {"request_id": request_id, "hip_id": hip_id, "mode": mode})
        hospitals = (await db.scalars(
            select(Link.hospital_id).where(*matches).distinct().limit(2)
        )).all()
        if len(hospitals) != 1:
            return

        hospital_id = hospitals[0]
        await _set_link_tenant(db, hospital_id)
        settle = update(Link).where(*matches, Link.hospital_id == hospital_id, Link.status == "PENDING")
        if abha_address is not None:
            settle = settle.where(Link.abha_address == abha_address)
        await db.execute(settle.values(
            status="LINKED" if succeeded else "FAILED",
            linked_at=datetime.now(UTC) if succeeded else None,
        ))
