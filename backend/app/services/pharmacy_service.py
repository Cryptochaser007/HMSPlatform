"""Pharmacy service: drug management, inventory, dispensing."""

from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.clinical import Prescription, PrescriptionItem, PrescriptionStatus
from app.models.encounter import Encounter
from app.models.pharmacy import Dispensing, Drug, DrugInventory
from app.schemas.pharmacy import DispensingCreate, DrugCreate, DrugInventoryCreate, DrugUpdate


class PharmacyService:
    """Business logic for drug catalog, inventory, and dispensing."""

    # ── Drug catalog ────────────────────────────────────────────────────

    async def create_drug(self, db: AsyncSession, data: DrugCreate) -> Drug:
        drug = Drug(**data.model_dump(), is_hospital_formulary=True)
        db.add(drug)
        await db.flush()
        await db.refresh(drug)
        return drug

    async def search_drugs(
        self,
        db: AsyncSession,
        name: str | None = None,
        generic_name: str | None = None,
        drug_type: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        query = select(Drug).where(Drug.is_deleted == False, Drug.is_active == True)
        if name:
            query = query.where(Drug.name.ilike(f"%{name}%"))
        if generic_name:
            query = query.where(Drug.generic_name.ilike(f"%{generic_name}%"))
        if drug_type:
            query = query.where(Drug.drug_type == drug_type)

        count_q = select(func.count()).select_from(query.subquery())
        total = (await db.execute(count_q)).scalar() or 0

        query = query.order_by(Drug.name).offset((page - 1) * page_size).limit(page_size)
        result = await db.execute(query)
        return {
            "items": list(result.scalars().all()),
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def update_drug(self, db: AsyncSession, drug_id: str, data: DrugUpdate) -> Drug:
        result = await db.execute(select(Drug).where(
            Drug.id == drug_id, Drug.hospital_id == text("public.hms_current_hospital_id()"),
        ))
        drug = result.scalar_one_or_none()
        if drug is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Drug not found")
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(drug, field, value)
        await db.flush()
        await db.refresh(drug)
        return drug

    # ── Inventory ───────────────────────────────────────────────────────

    async def add_inventory(self, db: AsyncSession, data: DrugInventoryCreate) -> DrugInventory:
        if not await db.scalar(select(Drug.id).where(
            Drug.id == data.drug_id, Drug.is_active.is_(True), Drug.is_deleted.is_(False),
            Drug.cdci_type != "SUBSTANCE",
            or_(Drug.hospital_id.is_(None), Drug.hospital_id == text("public.hms_current_hospital_id()")),
        )):
            raise HTTPException(404, "Medicine is unavailable")
        inventory = DrugInventory(**data.model_dump())
        db.add(inventory)
        await db.flush()
        await db.refresh(inventory)
        return inventory

    async def get_stock_alerts(self, db: AsyncSession) -> list:
        """Drugs below reorder level."""
        result = await db.execute(
            select(DrugInventory, Drug)
            .join(Drug, DrugInventory.drug_id == Drug.id)
            .where(
                DrugInventory.quantity_in_stock <= DrugInventory.reorder_level,
                DrugInventory.is_deleted == False,
            )
        )
        alerts = []
        for inv, drug in result.all():
            alerts.append(
                {
                    "drug_id": drug.id,
                    "drug_name": drug.name,
                    "batch_number": inv.batch_number,
                    "quantity_in_stock": inv.quantity_in_stock,
                    "reorder_level": inv.reorder_level,
                }
            )
        return alerts

    async def get_expiry_alerts(self, db: AsyncSession, days: int = 90) -> list:
        """Drugs expiring within N days."""
        threshold = date.today() + timedelta(days=days)
        result = await db.execute(
            select(DrugInventory, Drug)
            .join(Drug, DrugInventory.drug_id == Drug.id)
            .where(
                DrugInventory.expiry_date <= threshold,
                DrugInventory.quantity_in_stock > 0,
                DrugInventory.is_deleted == False,
            )
            .order_by(DrugInventory.expiry_date)
        )
        return [
            {
                "drug_id": drug.id,
                "drug_name": drug.name,
                "batch_number": inv.batch_number,
                "expiry_date": inv.expiry_date.isoformat(),
                "quantity_in_stock": inv.quantity_in_stock,
            }
            for inv, drug in result.all()
        ]

    # ── Dispensing ──────────────────────────────────────────────────────

    async def dispense_medication(
        self, db: AsyncSession, data: DispensingCreate, patient_id: str, user_id: str
    ) -> Dispensing:
        match = (
            await db.execute(
                select(PrescriptionItem, Prescription)
                .join(Prescription, Prescription.id == PrescriptionItem.prescription_id)
                .join(Encounter, Encounter.id == Prescription.encounter_id)
                .where(
                    PrescriptionItem.id == data.prescription_item_id,
                    Encounter.patient_id == patient_id,
                    Prescription.status.in_(
                        [PrescriptionStatus.SIGNED, PrescriptionStatus.DISPENSED]
                    ),
                    PrescriptionItem.is_deleted.is_(False),
                    Prescription.is_deleted.is_(False),
                    Encounter.is_deleted.is_(False),
                )
                .with_for_update(of=PrescriptionItem)
            )
        ).one_or_none()
        if match is None:
            raise HTTPException(404, "Signed prescription item for this patient not found")
        item, prescription = match
        if data.dispensing_id:
            prior = await db.get(Dispensing, str(data.dispensing_id))
            if prior:
                if (
                    prior.prescription_item_id,
                    prior.drug_inventory_id,
                    prior.quantity_dispensed,
                    prior.patient_id,
                ) != (item.id, data.drug_inventory_id, data.quantity, patient_id):
                    raise HTTPException(409, "Dispensing ID already used with different details")
                return prior
        already = await db.scalar(
            select(func.coalesce(func.sum(Dispensing.quantity_dispensed), 0)).where(
                Dispensing.prescription_item_id == item.id, Dispensing.is_deleted.is_(False)
            )
        )
        if (already or 0) + data.quantity > item.quantity:
            raise HTTPException(409, "Dispensing exceeds the prescribed quantity")

        # Validate and lock the stock batch in the same transaction as the ledger event.
        inv_result = await db.execute(
            select(DrugInventory)
            .where(DrugInventory.id == data.drug_inventory_id, DrugInventory.is_deleted.is_(False))
            .with_for_update()
        )
        inventory = inv_result.scalar_one_or_none()
        if inventory is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Inventory batch not found"
            )
        if not item.drug_id or item.drug_id != inventory.drug_id:
            raise HTTPException(409, "Inventory batch does not match the prescribed drug")
        if inventory.quantity_in_stock < data.quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient stock. Available: {inventory.quantity_in_stock}",
            )
        if inventory.expiry_date < date.today():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot dispense expired medication",
            )

        # Deduct stock
        inventory.quantity_in_stock -= data.quantity

        dispensing = Dispensing(
            prescription_item_id=data.prescription_item_id,
            drug_inventory_id=data.drug_inventory_id,
            patient_id=patient_id,
            dispensed_by=user_id,
            quantity_dispensed=data.quantity,
            dispensed_at=datetime.now(UTC),
            notes=data.notes,
        )
        if data.dispensing_id:
            dispensing.id = str(data.dispensing_id)
        db.add(dispensing)
        await db.flush()

        if prescription.status == PrescriptionStatus.SIGNED:
            prescription.status = PrescriptionStatus.DISPENSED

        await db.flush()
        await db.refresh(dispensing)
        return dispensing

    async def get_pending_prescriptions(self, db: AsyncSession) -> list:
        """Get signed prescriptions pending dispensing."""
        result = await db.execute(
            select(Prescription)
            .where(
                Prescription.status == PrescriptionStatus.SIGNED,
                Prescription.is_deleted == False,
            )
            .order_by(Prescription.created_at.asc())
        )
        return list(result.scalars().all())


pharmacy_service = PharmacyService()
