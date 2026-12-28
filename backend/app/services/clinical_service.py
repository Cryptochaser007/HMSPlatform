"""Clinical service: notes, prescriptions, vitals, patient history."""


import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import AuditAction, get_audit_logger
from app.core.encryption import decrypt_field
from app.core.rbac import Permission, Role, has_permission
from app.core.wasa_security import mask_identifier
from app.models.clinical import ClinicalNote, Prescription, PrescriptionItem, PrescriptionStatus
from app.models.encounter import Encounter, EncounterStatus
from app.models.laboratory import LabOrder, LabOrderStatus, LabResult, LabTest
from app.models.patient import Patient
from app.models.radiology import RadiologyOrder, RadiologyOrderStatus, RadiologyReport
from app.schemas.clinical import (
    AllergyReview,
    ClinicalNoteCreate,
    ClinicalNoteResponse,
    ClinicalNoteUpdate,
    ConsultationComplete,
    ConsultationContext,
    ConsultationHistory,
    ConsultationImagingResult,
    ConsultationLabResult,
    ConsultationPatient,
    ConsultationResult,
    PrescriptionContext,
    PrescriptionCreate,
    PrescriptionResponse,
)
from app.schemas.encounter import EncounterResponse
from app.schemas.laboratory import LabOrderCreate, LabResultResponse
from app.schemas.radiology import RadiologyOrderCreate, RadiologyReportResponse
from app.services import rx_allergy
from app.services.encounter_service import OPD_TIMEZONE, encounter_service
from app.services.lab_service import lab_service
from app.services.radiology_service import radiology_service

TENANT = rx_allergy.TENANT


def finalize_note(note: ClinicalNote) -> None:
    note.finalized_at = datetime.now(UTC)
    fields = (
        "id", "hospital_id", "encounter_id", "author_id", "note_type", "subjective", "objective",
        "assessment", "plan", "vitals", "icd_codes", "is_amendment", "amended_from_id", "finalized_at",
    )
    canonical = json.dumps({key: getattr(note, key) for key in fields},
                           sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    note.digital_signature = sha256(canonical.encode()).hexdigest()


def whatsapp_number(patient: Patient) -> str | None:
    if not patient.notifications_enabled or "WHATSAPP" not in patient.notification_channels:
        return None
    number = "".join(ch for ch in (patient.phone or "") if ch in "0123456789")
    if len(number) == 10:
        number = "91" + number
    return number if len(number) == 12 and number.startswith("91") and number[2] in "6789" else None


class ClinicalService:
    """Business logic for EMR: clinical notes, prescriptions, vitals."""

    async def create_clinical_note(
        self, db: AsyncSession, data: ClinicalNoteCreate, author_id: str,
        *, finalized_id: str | None = None,
    ) -> ClinicalNote:
        # Calculate BMI if weight and height provided
        vitals_dict = None
        if data.vitals:
            vitals_dict = data.vitals.model_dump(exclude_none=True)
            if data.vitals.weight and data.vitals.height:
                height_m = data.vitals.height / 100.0
                vitals_dict["bmi"] = round(data.vitals.weight / (height_m * height_m), 1)

        note = ClinicalNote(
            encounter_id=data.encounter_id,
            author_id=author_id,
            note_type=data.note_type,
            subjective=data.subjective,
            objective=data.objective,
            assessment=data.assessment,
            plan=data.plan,
            vitals=vitals_dict,
            icd_codes=data.icd_codes,
        )
        if finalized_id:
            note.id = finalized_id
        db.add(note)
        await db.flush()
        await db.refresh(note)
        return note

    async def get_notes_for_encounter(
        self, db: AsyncSession, encounter_id: str
    ) -> list:
        result = await db.execute(
            select(ClinicalNote)
            .where(
                ClinicalNote.hospital_id == TENANT,
                ClinicalNote.encounter_id == encounter_id,
                ClinicalNote.is_deleted == False,
            )
            .order_by(ClinicalNote.created_at.desc())
        )
        return list(result.scalars().all())

    async def amend_note(
        self, db: AsyncSession, note_id: str, data: ClinicalNoteUpdate, author_id: str
    ) -> ClinicalNote:
        """Create an amendment linked to the original note (immutable history)."""
        original = await db.execute(
            select(ClinicalNote).where(
                ClinicalNote.id == note_id, ClinicalNote.hospital_id == TENANT,
                ClinicalNote.is_deleted.is_(False),
            )
        )
        original_note = original.scalar_one_or_none()
        if original_note is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")

        vitals_dict = None
        if data.vitals:
            vitals_dict = data.vitals.model_dump(exclude_none=True)

        amendment = ClinicalNote(
            encounter_id=original_note.encounter_id,
            author_id=author_id,
            note_type=original_note.note_type,
            subjective=data.subjective or original_note.subjective,
            objective=data.objective or original_note.objective,
            assessment=data.assessment or original_note.assessment,
            plan=data.plan or original_note.plan,
            vitals=vitals_dict or original_note.vitals,
            icd_codes=data.icd_codes or original_note.icd_codes,
            is_amendment=True,
            amended_from_id=note_id,
        )
        db.add(amendment)
        await db.flush()
        await db.refresh(amendment)
        if original_note.finalized_at is not None:
            finalize_note(amendment)
            await db.flush()
        return amendment

    async def create_prescription(
        self, db: AsyncSession, data: PrescriptionCreate, doctor_id: str
    ) -> tuple[Prescription, AllergyReview]:
        products = await rx_allergy.catalog_drugs(db, data.items)
        review = await rx_allergy.check(db, data.encounter_id, data.items, products)
        prescription = Prescription(
            encounter_id=data.encounter_id,
            doctor_id=doctor_id,
            status=PrescriptionStatus.DRAFT,
            notes=data.notes,
            clinical_context=data.clinical_context.model_dump(mode="json") if data.clinical_context else None,
        )
        db.add(prescription)
        await db.flush()

        for item_data in data.items:
            selected = products.get(item_data.drug_id) if item_data.drug_id else None
            item = PrescriptionItem(
                prescription_id=prescription.id,
                drug_id=item_data.drug_id,
                drug_name=selected.name if selected else item_data.drug_name,
                snomed_ct_code=selected.snomed_ct_code if selected else None,
                dosage=item_data.dosage,
                frequency=item_data.frequency,
                route=item_data.route,
                duration_days=item_data.duration_days,
                quantity=item_data.quantity,
                instructions=item_data.instructions,
                meal_timing=item_data.meal_timing,
                is_substitutable=item_data.is_substitutable,
            )
            db.add(item)

        await db.flush()
        await db.refresh(prescription, attribute_names=["items"])
        return prescription, review

    async def get_prescriptions_for_encounter(
        self, db: AsyncSession, encounter_id: str
    ) -> list:
        result = await db.execute(
            select(Prescription)
            .options(selectinload(Prescription.items.and_(
                PrescriptionItem.hospital_id == TENANT, PrescriptionItem.is_deleted.is_(False),
            )))
            .where(
                Prescription.hospital_id == TENANT,
                Prescription.encounter_id == encounter_id,
                Prescription.is_deleted == False,
            )
            .order_by(Prescription.created_at.desc())
        )
        return list(result.scalars().all())

    async def sign_prescription(
        self, db: AsyncSession, prescription_id: str, doctor_id: str, allergy_review: str | None = None,
        overlap_reason: str | None = None,
    ) -> tuple[Prescription, AllergyReview]:
        result = await db.execute(
            select(Prescription).options(selectinload(Prescription.items.and_(PrescriptionItem.is_deleted.is_(False)))).where(
                Prescription.id == prescription_id, Prescription.is_deleted.is_(False),
                Prescription.hospital_id == text("public.hms_current_hospital_id()"),
            ).with_for_update()
        )
        prescription = result.scalar_one_or_none()
        if prescription is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Prescription not found")
        if prescription.doctor_id != doctor_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the prescribing doctor can sign",
            )
        if prescription.status != PrescriptionStatus.DRAFT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only draft prescriptions can be signed",
            )
        review = await rx_allergy.check(db, prescription.encounter_id, prescription.items)
        if (review.warnings or review.overlaps) and review.allergy_review != allergy_review:
            raise HTTPException(409, {
                "message": "Review the medication warnings before signing.",
                **review.model_dump(),
            })
        if review.overlaps and overlap_reason and overlap_reason.strip():
            prescription.clinical_context = {
                **(prescription.clinical_context or {}), "overlap_reason": overlap_reason.strip(),
            }
        prescription.status = PrescriptionStatus.SIGNED
        prescription.signed_at = datetime.now(UTC)
        await db.flush()
        return prescription, review

    async def last_signed_prescription(self, db: AsyncSession, patient_id: str) -> Prescription:
        tenant = rx_allergy.TENANT
        result = await db.scalar(select(Prescription).options(
            selectinload(Prescription.items.and_(PrescriptionItem.is_deleted.is_(False))),
        ).join(
            Encounter, (Encounter.id == Prescription.encounter_id) & (Encounter.hospital_id == Prescription.hospital_id),
        ).join(Patient, (Patient.id == Encounter.patient_id) & (Patient.hospital_id == Encounter.hospital_id)).where(
            Prescription.hospital_id == tenant, Patient.id == patient_id,
            Patient.is_deleted.is_(False), Encounter.is_deleted.is_(False), Prescription.is_deleted.is_(False),
            Prescription.status.in_([PrescriptionStatus.SIGNED, PrescriptionStatus.DISPENSED]),
        ).order_by(func.coalesce(Prescription.signed_at, Prescription.created_at).desc(), Prescription.id.desc()).limit(1))
        if result is None:
            raise HTTPException(404, "No signed prescription found for this patient")
        return result

    async def get_patient_history(self, db: AsyncSession, patient_id: str) -> dict:
        """Get complete medical timeline for a patient."""
        # Get all encounters
        enc_result = await db.execute(
            select(Encounter)
            .where(Encounter.patient_id == patient_id, Encounter.is_deleted == False)
            .order_by(Encounter.created_at.desc())
        )
        encounters = list(enc_result.scalars().all())

        encounter_ids = [e.id for e in encounters]

        # Get all clinical notes
        notes_result = await db.execute(
            select(ClinicalNote)
            .where(ClinicalNote.encounter_id.in_(encounter_ids))
            .order_by(ClinicalNote.created_at.desc())
        )
        notes = list(notes_result.scalars().all())

        # Get all prescriptions
        rx_result = await db.execute(
            select(Prescription)
            .options(selectinload(Prescription.items))
            .where(Prescription.encounter_id.in_(encounter_ids))
            .order_by(Prescription.created_at.desc())
        )
        prescriptions = list(rx_result.scalars().all())

        return {
            "encounters": encounters,
            "clinical_notes": notes,
            "prescriptions": prescriptions,
        }

    async def consultation_patient(self, db: AsyncSession, encounter: Encounter) -> Patient:
        patient = await db.scalar(select(Patient).where(
            Patient.id == encounter.patient_id, Patient.hospital_id == TENANT,
            Patient.is_deleted.is_(False),
        ))
        if patient is None:
            raise HTTPException(404, "Patient not found")
        return patient

    async def consultation_context(
        self, db: AsyncSession, encounter: Encounter, user: dict,
    ) -> ConsultationContext:
        self.check_consultation_access(encounter, user)
        patient = await self.consultation_patient(db, encounter)
        last_rx = None
        signed_rx = []
        if has_permission(Role(user["role"]), Permission.PRESCRIPTION_READ):
            try:
                last_rx = PrescriptionResponse.model_validate(await self.last_signed_prescription(db, patient.id))
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
            signed_rx = await self.signed_prescriptions(db, encounter.id)
        past_visits = list(await db.scalars(select(Encounter).where(
            Encounter.patient_id == patient.id, Encounter.hospital_id == TENANT,
            Encounter.id != encounter.id, Encounter.is_deleted.is_(False),
        ).order_by(Encounter.created_at.desc()).limit(12)))
        notes = await self.get_notes_for_encounter(db, encounter.id)
        handover = next((n for n in notes if n.note_type == "NURSING" and n.finalized_at and not n.is_amendment), None)
        nursing = ClinicalNoteResponse.model_validate(handover) if handover else None
        if nursing and handover and isinstance(handover.attachments, dict):
            encrypted = handover.attachments.get("triage_observation")
            if encrypted:
                nursing.objective = decrypt_field(encrypted)
        latest = next((n for n in notes if n.note_type != "NURSING"), None)
        return ConsultationContext(
            **EncounterResponse.model_validate(encounter).model_dump(),
            patient=ConsultationPatient(
                id=patient.id, first_name=patient.first_name, last_name=patient.last_name,
                registration_number=patient.registration_number, date_of_birth=patient.date_of_birth,
                gender=patient.gender, blood_group=patient.blood_group, allergies=patient.allergies or [],
                abha_masked=mask_identifier(patient.abha_id) if patient.abha_id else None,
                whatsapp_available=whatsapp_number(patient) is not None,
            ),
            latest_note=ClinicalNoteResponse.model_validate(latest) if latest else None,
            nursing_handover=nursing,
            last_prescription=last_rx, signed_prescriptions=signed_rx,
            past_visits=[EncounterResponse.model_validate(visit) for visit in past_visits],
        )

    @staticmethod
    def check_consultation_access(encounter: Encounter, user: dict) -> None:
        if encounter.hospital_id != user["hospital_id"]:
            raise HTTPException(404, "Encounter not found")
        if user["role"] == Role.DOCTOR and encounter.doctor_id != user["user_id"]:
            raise HTTPException(403, "This consultation is assigned to another doctor")

    async def consultation_history(self, db: AsyncSession, encounter: Encounter, user: dict) -> ConsultationHistory:
        self.check_consultation_access(encounter, user)
        visits = select(Encounter.id).where(
            Encounter.hospital_id == TENANT, Encounter.patient_id == encounter.patient_id,
            Encounter.is_deleted.is_(False),
        )
        notes = await db.scalars(select(ClinicalNote).where(
            ClinicalNote.hospital_id == TENANT, ClinicalNote.encounter_id.in_(visits),
            ClinicalNote.is_deleted.is_(False),
        ).order_by(ClinicalNote.created_at.desc()).limit(30))
        labs = []
        if has_permission(Role(user["role"]), Permission.LAB_ORDER_READ):
            orders = await db.execute(select(LabOrder, LabTest).join(
                LabTest, (LabTest.id == LabOrder.test_id) & (LabTest.hospital_id == LabOrder.hospital_id),
            ).where(
                LabOrder.hospital_id == TENANT, LabOrder.patient_id == encounter.patient_id,
                LabOrder.is_deleted.is_(False),
            ).options(selectinload(LabOrder.results.and_(
                LabResult.hospital_id == TENANT, LabResult.verified_at.is_not(None), LabResult.is_deleted.is_(False),
            ))).order_by(LabOrder.created_at.desc()).limit(30))
            now = datetime.now(UTC)
            for order, test in orders:
                verified_at = max((item.verified_at for item in order.results), default=None)
                labs.append(ConsultationLabResult(
                    id=order.id, name=test.name, status=order.status,
                    tat_breached=order.status != LabOrderStatus.CANCELLED and test.turnaround_hours > 0
                    and (verified_at or now) > order.created_at + timedelta(hours=test.turnaround_hours),
                    results=[LabResultResponse.model_validate(row) for row in order.results],
                ))
        imaging = []
        if has_permission(Role(user["role"]), Permission.RADIOLOGY_VIEW):
            scans = await db.scalars(select(RadiologyOrder).where(
                RadiologyOrder.hospital_id == TENANT, RadiologyOrder.patient_id == encounter.patient_id,
                RadiologyOrder.is_deleted.is_(False),
            ).options(selectinload(RadiologyOrder.report.and_(
                RadiologyReport.hospital_id == TENANT, RadiologyReport.verified_at.is_not(None),
                RadiologyReport.is_deleted.is_(False),
            ))).order_by(RadiologyOrder.created_at.desc()).limit(30))
            for scan in scans:
                imaging.append(ConsultationImagingResult(
                    id=scan.id, modality=scan.modality, body_part=scan.body_part, status=scan.status,
                    report=RadiologyReportResponse.model_validate(scan.report)
                    if scan.status == RadiologyOrderStatus.VERIFIED and scan.report else None,
                ))
        return ConsultationHistory(
            notes=[ClinicalNoteResponse.model_validate(note) for note in notes], labs=labs, radiology=imaging,
        )

    async def finalize_consultation(
        self, db: AsyncSession, encounter_id: str, data: ConsultationComplete, user: dict,
    ) -> ConsultationResult:
        encounter = await encounter_service.get_encounter(db, encounter_id, lock=True)
        self.check_consultation_access(encounter, user)
        if user["role"] != Role.DOCTOR:
            raise HTTPException(403, "Only the assigned doctor can sign the consultation")
        doctor_id = user["user_id"]
        required = (
            (data.prescription, Permission.PRESCRIPTION_CREATE),
            (data.labs, Permission.LAB_ORDER_CREATE),
            (data.radiology, Permission.RADIOLOGY_ORDER_CREATE),
        )
        for orders, permission in required:
            if orders and not has_permission(Role(user["role"]), permission):
                raise HTTPException(403, "You do not have permission to place one of the orders")
        # Match retries against the validated draft, including medications and orders.
        # No second copy of the clinical payload is persisted for idempotency.
        canonical = json.dumps(data.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        digest = sha256(canonical.encode()).hexdigest()
        note_id = str(uuid5(NAMESPACE_URL, f"hms:consultation:{encounter.id}:{digest}"))
        if encounter.status == EncounterStatus.COMPLETED:
            prior = await db.get(ClinicalNote, note_id)
            if prior and prior.hospital_id == encounter.hospital_id and prior.finalized_at:
                return await self.consultation_result(db, encounter, prior)
            raise HTTPException(409, "Consultation already signed. Reload the signed record to review it.")
        if encounter.status != EncounterStatus.IN_PROGRESS:
            raise HTTPException(409, "Start the consultation before completing it")
        if data.follow_up_date and data.follow_up_date < datetime.now(OPD_TIMEZONE).date():
            raise HTTPException(422, "Follow-up cannot be in the past")

        note = await self.create_clinical_note(db, ClinicalNoteCreate(
            encounter_id=encounter.id, note_type="SOAP", subjective=data.subjective, objective=data.objective,
            assessment=data.assessment, plan=data.plan, icd_codes=data.icd_codes, vitals=data.vitals,
        ), doctor_id, finalized_id=note_id)
        finalize_note(note)
        await db.flush()
        audit = await get_audit_logger()
        if data.prescription:
            prescription, _ = await self.create_prescription(db, PrescriptionCreate(
                encounter_id=encounter.id, items=data.prescription,
                clinical_context=PrescriptionContext(
                    diagnosis=data.assessment, icd10_codes=data.icd_codes,
                    vitals=data.vitals, follow_up_date=data.follow_up_date,
                ),
            ), doctor_id)
            _, review = await self.sign_prescription(db, prescription.id, doctor_id, data.allergy_review,
                                                     data.overlap_reason)
        else:
            prescription, review = None, None
        labs = []
        for planned_lab in data.labs:
            labs.append(await lab_service.create_order(db, LabOrderCreate(
                encounter_id=encounter.id, patient_id=encounter.patient_id,
                test_id=str(planned_lab.test_id), priority=planned_lab.priority,
            ), doctor_id))
        scans = []
        for planned_scan in data.radiology:
            scans.append(await radiology_service.create_order(db, RadiologyOrderCreate(
                encounter_id=encounter.id, patient_id=encounter.patient_id, modality=planned_scan.modality,
                body_part=planned_scan.body_part, priority=planned_scan.priority,
            ), doctor_id))
        encounter.follow_up_date = data.follow_up_date
        await db.flush()
        # Existing ancillary and completion triggers post all applicable charges in this transaction.
        encounter = await encounter_service.complete_encounter(db, encounter.id)
        for entity, record in [("Prescription", prescription), *[("LabOrder", r) for r in labs],
                               *[("RadiologyOrder", r) for r in scans]]:
            if record is not None:
                await audit.log(db, user_id=doctor_id, action=AuditAction.CREATE, entity_type=entity,
                                entity_id=record.id, new_value={"encounter_id": encounter.id})
        await audit.log(
            db, user_id=doctor_id, action=AuditAction.UPDATE, entity_type="Consultation", entity_id=encounter.id,
            new_value={"note_id": note.id, "status": "COMPLETED", "signature": note.digital_signature,
                       "allergy_warning_count": len(review.warnings) if review else 0},
        )
        return await self.consultation_result(db, encounter, note)

    async def consultation_result(
        self, db: AsyncSession, encounter: Encounter, note: ClinicalNote,
    ) -> ConsultationResult:
        orders = {}
        for model in (LabOrder, RadiologyOrder):
            orders[model] = list(await db.scalars(select(model.id).where(
                model.hospital_id == TENANT, model.encounter_id == encounter.id, model.is_deleted.is_(False),
            ).order_by(model.created_at, model.id)))
        prescriptions = await self.signed_prescriptions(db, encounter.id)
        return ConsultationResult(
            encounter=EncounterResponse.model_validate(encounter), note=ClinicalNoteResponse.model_validate(note),
            prescriptions=prescriptions, lab_order_ids=orders[LabOrder], radiology_order_ids=orders[RadiologyOrder],
            prescription_pdf_urls=[f"/api/v1/clinical/prescriptions/{rx.id}/pdf" for rx in prescriptions],
        )

    async def signed_prescriptions(self, db: AsyncSession, encounter_id: str) -> list[PrescriptionResponse]:
        return [
            PrescriptionResponse.model_validate(rx)
            for rx in await self.get_prescriptions_for_encounter(db, encounter_id)
            if rx.status in {
                PrescriptionStatus.SIGNED, PrescriptionStatus.PARTIALLY_DISPENSED, PrescriptionStatus.DISPENSED,
            }
        ]


clinical_service = ClinicalService()

