"""Encounter service: OPD/IPD workflow, queue, appointments."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy import Select, and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import with_expression

from app.core.rbac import Role
from app.core.redis_state import get_redis
from app.models.encounter import Encounter, EncounterStatus, EncounterType
from app.models.user import User
from app.schemas.encounter import EncounterCreate, EncounterUpdate
from app.services.departments import canonical, doctor_department, hospital_specialties

OPD_TIMEZONE = ZoneInfo("Asia/Kolkata")


class EncounterService:
    """Business logic for OPD/IPD encounters, queue, and appointments."""

    @staticmethod
    def _assignable_doctors(hospital_id: str):
        return select(User.id, User.full_name, User.department).where(
            User.hospital_id == hospital_id,
            User.role == Role.DOCTOR,
            User.is_active.is_(True),
            User.is_deleted.is_(False),
        )

    async def list_assignable_doctors(self, db: AsyncSession, hospital_id: str) -> list[dict[str, str | None]]:
        result = await db.execute(self._assignable_doctors(hospital_id).order_by(User.full_name, User.id))
        enabled = set(await hospital_specialties(db, hospital_id))
        return [{"id": row.id, "full_name": row.full_name, "department": dept if dept in enabled else None}
                for row in result for dept in [canonical(row.department)]]

    async def counter_visits(self, db: AsyncSession, hospital: str, patient: str) -> list[dict]:
        rows = await db.execute(text("""
            SELECT e.id, e.doctor_id, u.full_name AS doctor, e.department, e.status,
                   e.token_number, a.id AS appointment_id, e.appointment_time
            FROM public.encounters e
            JOIN public.users u ON (u.hospital_id,u.id)=(e.hospital_id,e.doctor_id)
            LEFT JOIN public.appointments a ON (a.hospital_id,a.patient_id,a.encounter_id)=
                (e.hospital_id,e.patient_id,e.id) AND a.status='BOOKED'
            WHERE e.hospital_id=:hid AND e.patient_id=:patient AND NOT e.is_deleted
              AND e.encounter_type='OPD'
              AND ((e.status='SCHEDULED' AND a.id IS NOT NULL AND a.preferred_date=:day)
                OR (e.status IN ('CHECKED_IN','IN_PROGRESS','COMPLETED')
                    AND (e.check_in_time AT TIME ZONE 'Asia/Kolkata')::date=:day))
            ORDER BY e.created_at DESC
        """), {"hid": hospital, "patient": patient, "day": datetime.now(OPD_TIMEZONE).date()})
        return [dict(row) for row in rows.mappings()]

    async def create_encounter(
        self, db: AsyncSession, data: EncounterCreate, hospital_id: str,
    ) -> Encounter:
        doctor_id = str(data.doctor_id)
        if data.counter_walk_in:
            if data.encounter_type != "OPD" or data.appointment_time is not None:
                raise HTTPException(422, "Counter check-in requires an OPD walk-in")
            from uuid import UUID

            try:
                patient = str(UUID(data.patient_id))
            except ValueError:
                raise HTTPException(422, "Invalid patient identifier") from None
            # Serialize simultaneous counter retries before allocating a new token.
            found = await db.scalar(text("""
                SELECT id FROM public.patients WHERE hospital_id=:hid AND id=:pid
                AND NOT is_deleted FOR UPDATE
            """), {"hid": hospital_id, "pid": patient})
            if not found:
                raise HTTPException(404, "Patient unavailable")
            visits = await self.counter_visits(db, hospital_id, patient)
            if any(str(v["doctor_id"]) == doctor_id for v in visits):
                raise HTTPException(409, "A visit already exists today. Refresh and use the existing visit.")
        result = await db.execute(self._assignable_doctors(hospital_id).where(User.id == doctor_id))
        doctor = result.one_or_none()
        if doctor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignable doctor not found")

        # Assign token number for OPD walk-ins
        department = data.department
        token_number = None
        if data.encounter_type == "OPD":
            if data.appointment_time is not None:
                raise HTTPException(422, "Use Appointments to schedule an OPD visit")
            department = await doctor_department(db, hospital_id, doctor.department)
            if canonical(data.department) != department:
                raise HTTPException(422, "The selected doctor does not belong to this department. Refresh the doctor list.")
            if data.appointment_time is None:
                token_number = await self._get_next_token(db, department, hospital_id)

        initial_status = EncounterStatus.SCHEDULED
        if data.appointment_time is None:
            initial_status = EncounterStatus.CHECKED_IN  # Walk-in

        encounter = Encounter(
            patient_id=data.patient_id,
            doctor_id=doctor_id,
            encounter_type=data.encounter_type,
            status=initial_status,
            token_number=token_number,
            appointment_time=data.appointment_time,
            check_in_time=datetime.now(UTC) if initial_status == EncounterStatus.CHECKED_IN else None,
            department=department,
            chief_complaint=data.chief_complaint,
            priority=data.priority,
        )
        db.add(encounter)
        await db.flush()
        await db.refresh(encounter)
        return encounter

    async def get_encounter(self, db: AsyncSession, encounter_id: str, *, lock: bool = False) -> Encounter:
        query = select(Encounter).where(Encounter.id == encounter_id, Encounter.is_deleted == False)
        result = await db.execute(query.with_for_update().execution_options(populate_existing=True) if lock else query)
        encounter = result.scalar_one_or_none()
        if encounter is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encounter not found")
        return encounter

    @staticmethod
    def _with_doctor_name(query: Select[tuple[Encounter]]) -> Select[tuple[Encounter]]:
        # Preserve the token if its doctor is no longer visible. The assignment is
        # historical, so a doctor who is currently inactive can still be named.
        return query.outerjoin(User, and_(
            User.id == Encounter.doctor_id,
            User.hospital_id == Encounter.hospital_id,
            User.role == Role.DOCTOR,
            User.is_deleted.is_(False),
        )).options(with_expression(Encounter.doctor_name, User.full_name))

    async def list_encounters(
        self,
        db: AsyncSession,
        page: int = 1,
        page_size: int = 20,
        department: str | None = None,
        doctor_id: str | None = None,
        encounter_type: str | None = None,
        status_filter: str | None = None,
        date_filter: date | None = None,
        waiting_scope: str | None = None,
    ) -> dict:
        query = select(Encounter).where(Encounter.is_deleted == False)

        if department:
            query = query.where(Encounter.department == department)
        if doctor_id:
            query = query.where(Encounter.doctor_id == doctor_id)
        if encounter_type:
            query = query.where(Encounter.encounter_type == encounter_type)
        if status_filter:
            query = query.where(Encounter.status == status_filter)
        arrival = func.coalesce(Encounter.check_in_time, Encounter.appointment_time, Encounter.created_at)
        visit_day = func.date(func.timezone("Asia/Kolkata", arrival))
        if date_filter:
            query = query.where(visit_day == date_filter)
        if waiting_scope:
            today = datetime.now(OPD_TIMEZONE).date()
            query = query.where(
                Encounter.encounter_type == EncounterType.OPD,
                Encounter.status == EncounterStatus.CHECKED_IN,
                visit_day == today if waiting_scope == "today" else visit_day < today,
            )

        count_q = select(func.count()).select_from(query.subquery())
        total = (await db.execute(count_q)).scalar() or 0

        # Order before pagination so the longest wait is on the first page.
        order = arrival.asc() if waiting_scope else Encounter.created_at.desc()
        query = query.order_by(order, Encounter.id).offset((page - 1) * page_size).limit(page_size)
        result = await db.execute(self._with_doctor_name(query))
        items = result.scalars().all()

        return {"items": items, "total": total, "page": page, "page_size": page_size}

    async def check_in(self, db: AsyncSession, encounter_id: str) -> Encounter:
        encounter = await self.get_encounter(db, encounter_id, lock=True)
        if encounter.status not in (EncounterStatus.SCHEDULED,):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot check in from status {encounter.status}",
            )
        if encounter.appointment_time and encounter.appointment_time.astimezone(OPD_TIMEZONE).date() != datetime.now(OPD_TIMEZONE).date():
            raise HTTPException(409, "Check-in is available on the scheduled date")
        encounter.status = EncounterStatus.CHECKED_IN
        encounter.check_in_time = datetime.now(UTC)
        if encounter.token_number is None:
            encounter.token_number = await self._get_next_token(db, encounter.department, encounter.hospital_id)
        await db.flush()
        return encounter

    async def start_consultation(self, db: AsyncSession, encounter_id: str, doctor_id: str) -> Encounter:
        encounter = await self.get_encounter(db, encounter_id, lock=True)
        if encounter.status == EncounterStatus.IN_PROGRESS:
            return encounter
        if encounter.status != EncounterStatus.CHECKED_IN:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Patient must be checked in first",
            )
        encounter.status = EncounterStatus.IN_PROGRESS
        encounter.start_time = datetime.now(UTC)
        await db.flush()
        return encounter

    async def complete_encounter(self, db: AsyncSession, encounter_id: str) -> Encounter:
        encounter = await self.get_encounter(db, encounter_id, lock=True)
        if encounter.status != EncounterStatus.IN_PROGRESS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Encounter must be in progress to complete",
            )
        encounter.status = EncounterStatus.COMPLETED
        encounter.end_time = datetime.now(UTC)
        await db.flush()
        return encounter

    async def update_encounter(
        self, db: AsyncSession, encounter_id: str, data: EncounterUpdate
    ) -> Encounter:
        encounter = await self.get_encounter(db, encounter_id, lock=True)
        update_data = data.model_dump(exclude_unset=True)
        if "status" in update_data:
            try:
                new_status = EncounterStatus(update_data["status"])
            except ValueError as exc:
                raise HTTPException(422, "Invalid encounter status") from exc
            if encounter.encounter_type == EncounterType.OPD and new_status != encounter.status:
                arrival = encounter.check_in_time or encounter.appointment_time or encounter.created_at
                if encounter.status == EncounterStatus.CANCELLED or (
                    encounter.status == EncounterStatus.CHECKED_IN
                    and arrival.astimezone(OPD_TIMEZONE).date() < datetime.now(OPD_TIMEZONE).date()
                ):
                    raise HTTPException(409, "Review the earlier OPD check-in first.")
            managed = await db.scalar(text("""
                SELECT EXISTS (SELECT 1 FROM public.appointments
                WHERE hospital_id=:hospital AND encounter_id=:encounter)
            """), {"hospital": encounter.hospital_id, "encounter": encounter.id})
            if managed and new_status != encounter.status:
                allowed = {
                    EncounterStatus.CHECKED_IN: {EncounterStatus.IN_PROGRESS, EncounterStatus.COMPLETED},
                    EncounterStatus.IN_PROGRESS: {EncounterStatus.COMPLETED},
                }
                if new_status not in allowed.get(encounter.status, set()):
                    raise HTTPException(409, "Use Appointments to change the status of this booking")
                if new_status == EncounterStatus.IN_PROGRESS:
                    encounter.start_time = datetime.now(UTC)
                if new_status == EncounterStatus.COMPLETED:
                    encounter.end_time = datetime.now(UTC)
        for field, value in update_data.items():
            setattr(encounter, field, value)
        encounter.updated_at = datetime.now(UTC)
        await db.flush()
        await db.refresh(encounter)
        return encounter

    async def get_queue(self, db: AsyncSession, department: str) -> list:
        """Get OPD queue for a department, ordered by priority and token."""
        today = datetime.now(OPD_TIMEZONE).date()
        result = await db.execute(
            self._with_doctor_name(select(Encounter))
            .where(
                Encounter.department == department,
                Encounter.encounter_type == EncounterType.OPD,
                Encounter.status.in_([EncounterStatus.CHECKED_IN, EncounterStatus.IN_PROGRESS]),
                func.date(func.timezone("Asia/Kolkata", func.coalesce(
                    Encounter.check_in_time, Encounter.appointment_time, Encounter.created_at,
                ))) == today,
                Encounter.is_deleted == False,
            )
            .order_by(
                Encounter.priority.desc(),
                Encounter.token_number.asc(),
            )
        )
        encounters = result.scalars().all()

        queue = []
        for idx, enc in enumerate(encounters):
            queue.append({
                "token_number": enc.token_number,
                "patient_id": enc.patient_id,
                "patient_name": "—",  # Filled by API layer after decryption
                "doctor_name": enc.doctor_name or "—",
                "department": enc.department,
                "status": enc.status.value if hasattr(enc.status, "value") else enc.status,
                "check_in_time": enc.check_in_time,
                "estimated_wait_minutes": idx * 15,  # Simple estimate: 15 min per patient
            })
        return queue

    async def get_appointment_slots(
        self, db: AsyncSession, doctor_id: str, target_date: date
    ) -> dict:
        from app.services.appointment_service import appointment_service

        hospital = await db.scalar(text("SELECT public.hms_current_hospital_id()::text"))
        schedule = await appointment_service.slots(db, str(hospital), doctor_id, target_date)
        return {
            "doctor_id": doctor_id,
            "doctor_name": schedule["doctor_name"],
            "date": target_date,
            "available_slots": [slot["start_time"].strftime("%H:%M") for slot in schedule["slots"]
                                if slot["status"] == "AVAILABLE"],
        }

    async def _get_next_token(self, db: AsyncSession, department: str, hospital: str, *, exclude: int | None = None) -> int:
        today = datetime.now(OPD_TIMEZONE).date()
        key = f"opd:token:{hospital}:{today}:{department}"
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": key})
        floor = await db.scalar(select(func.max(Encounter.token_number)).where(
            Encounter.hospital_id == hospital, Encounter.department == department,
            func.date(func.timezone("Asia/Kolkata", func.coalesce(Encounter.check_in_time, Encounter.created_at))) == today,
        )) or 0
        cache = await get_redis()
        try:
            if int(await cache.get(key) or 0) < floor:
                await cache.set(key, str(floor), ex=172800)
            token = await cache.incr(key)
            await cache.expire(key, 172800)
            # A cache restart between the read and increment cannot reuse a committed token.
            token = max(token, floor + 1)
        except RedisError:
            token = floor + 1
        return token + int(token == exclude)


encounter_service = EncounterService()

