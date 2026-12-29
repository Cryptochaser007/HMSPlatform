"""Pharmacy, Drug Inventory, and Dispensing endpoints."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, get_audit_logger
from app.core.database import get_db
from app.core.dependencies import PaginationParams, get_pagination
from app.core.rbac import Permission
from app.core.security import get_current_user, require_permissions
from app.schemas.clinical import PrescriptionResponse
from app.schemas.pharmacy import (
    DispensingCreate,
    DispensingResponse,
    DrugCreate,
    DrugInventoryCreate,
    DrugInventoryResponse,
    DrugResponse,
    QuickStockBatch,
    StockAlertResponse,
)
from app.schemas.rx_catalog import MedicineMatch, MedicineSearchResponse
from app.services import rx_catalog_service
from app.services.pharmacy_service import pharmacy_service

router = APIRouter(prefix="/pharmacy", tags=["Pharmacy & Inventory"])


@router.get("/drugs/search", response_model=MedicineSearchResponse | list[MedicineMatch],
            dependencies=[Depends(require_permissions(Permission.DRUG_INVENTORY_READ.value))])
async def medicine_autocomplete(
    response: Response,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    q: str = Query(min_length=2, max_length=100),
    in_stock_only: bool = False, quick: bool = False,
    include_metadata: bool = False,
    limit: int = Query(20, ge=1, le=50),
) -> dict | list[dict]:
    hospital = current_user["hospital_id"]
    response.headers["Cache-Control"] = "private, no-store"
    inhouse = await rx_catalog_service.search_mode(db, hospital)
    response.headers["X-Has-Inhouse-Pharmacy"] = str(inhouse).lower()
    items = await rx_catalog_service.search(db, hospital, q, in_stock_only, limit,
                                            actor=current_user["user_id"], inhouse=inhouse, quick=quick)
    return {"has_inhouse_pharmacy": inhouse, "items": items} if include_metadata else items


@router.post("/drugs/{drug_id}/favorite")
@router.delete("/drugs/{drug_id}/favorite")
async def toggle_favorite(
    drug_id: UUID, request: Request, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    if user["role"] != "DOCTOR":
        raise HTTPException(403, "Only doctors can manage their personal favorites")
    enabled = request.method == "POST"
    await rx_catalog_service.favorite(db, user["hospital_id"], user["user_id"], drug_id, enabled)
    return {"is_doctor_favorite": enabled}


@router.post(
    "/drugs",
    response_model=DrugResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permissions(Permission.PHARMACY_MANAGE.value))],
)
async def add_drug(
    data: DrugCreate,
    db: AsyncSession = Depends(get_db),
) -> DrugResponse:
    """Add a new drug to the hospital master formulary."""
    drug = await pharmacy_service.create_drug(db, data)
    return DrugResponse.model_validate(drug)


@router.get(
    "/drugs",
    dependencies=[Depends(require_permissions(Permission.DRUG_INVENTORY_READ.value))],
)
async def search_drugs(
    name: str | None = Query(None),
    generic_name: str | None = Query(None),
    drug_type: str | None = Query(None),
    pagination: PaginationParams = Depends(get_pagination),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Search medications by brand name, generic name, or dosage form."""
    res = await pharmacy_service.search_drugs(
        db,
        name=name,
        generic_name=generic_name,
        drug_type=drug_type,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return {
        "items": [DrugResponse.model_validate(d) for d in res["items"]],
        "total": res["total"],
        "page": res["page"],
        "page_size": res["page_size"],
    }


@router.post(
    "/inventory",
    response_model=DrugInventoryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permissions(Permission.DRUG_INVENTORY_MANAGE.value))],
)
async def add_inventory_batch(
    data: DrugInventoryCreate,
    db: AsyncSession = Depends(get_db),
) -> DrugInventoryResponse:
    """Receive and record a new drug inventory batch with expiry and pricing."""
    inv = await pharmacy_service.add_inventory(db, data)
    return DrugInventoryResponse.model_validate(inv)


@router.post("/inventory/batch", response_model=DrugInventoryResponse, status_code=201,
             dependencies=[Depends(require_permissions(Permission.DRUG_INVENTORY_MANAGE.value))])
async def quick_stock_in(
    data: QuickStockBatch, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> DrugInventoryResponse:
    if user["role"] not in {"HOSPITAL_ADMIN", "PHARMACIST"}:
        raise HTTPException(403, "Only pharmacists and hospital administrators can stock medicines")
    hospital = user["hospital_id"]
    if not await rx_catalog_service.pharmacy_mode(db, hospital):
        raise HTTPException(409, "Enable in-house pharmacy mode before receiving stock")
    if not await db.scalar(text("SELECT CAST(:expiry AS date)>CURRENT_DATE"), {"expiry": data.expiry_date}):
        raise HTTPException(422, "The batch expiry must be in the future")
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
                     {"key": f"stock-batch:{hospital}:{data.drug_id}:{data.batch_number}"})
    if await db.scalar(text("""
        SELECT EXISTS(SELECT 1 FROM public.drug_inventory WHERE hospital_id=:hospital AND drug_id=:drug
            AND batch_number=:batch AND NOT is_deleted)
    """), {"hospital": hospital, "drug": data.drug_id, "batch": data.batch_number}):
        raise HTTPException(409, "This medicine batch is already recorded")
    item = await pharmacy_service.add_inventory(db, DrugInventoryCreate.model_validate(data.model_dump(mode="json")))
    await (await get_audit_logger()).log(
        db, user_id=user["user_id"], action=AuditAction.CREATE, entity_type="DrugInventoryBatch",
        entity_id=item.id, new_value={"drug_id": str(data.drug_id), "quantity": data.quantity_in_stock},
    )
    return DrugInventoryResponse.model_validate(item)


@router.post(
    "/dispense",
    response_model=DispensingResponse,
    dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_DISPENSE.value))],
)
async def dispense_medication(
    data: DispensingCreate,
    patient_id: str = Query(...),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DispensingResponse:
    """Dispense medication against prescription, deducting inventory."""
    dispensing = await pharmacy_service.dispense_medication(
        db, data, patient_id=patient_id, user_id=current_user["user_id"]
    )

    logger = await get_audit_logger()
    await logger.log(
        db,
        user_id=current_user["user_id"],
        action=AuditAction.CREATE,
        entity_type="Dispensing",
        entity_id=str(dispensing.id),
        new_value={"qty": dispensing.quantity_dispensed, "batch_id": str(dispensing.drug_inventory_id)},
    )
    return DispensingResponse.model_validate(dispensing)


@router.get(
    "/pending",
    response_model=list[PrescriptionResponse],
    dependencies=[Depends(require_permissions(Permission.PRESCRIPTION_READ.value))],
)
async def get_pending_prescriptions(
    db: AsyncSession = Depends(get_db),
) -> list[PrescriptionResponse]:
    """List signed prescriptions waiting for pharmacy fulfillment."""
    prescriptions = await pharmacy_service.get_pending_prescriptions(db)
    return [PrescriptionResponse.model_validate(p) for p in prescriptions]


@router.get(
    "/alerts/stock",
    response_model=list[StockAlertResponse],
    dependencies=[Depends(require_permissions(Permission.DRUG_INVENTORY_READ.value))],
)
async def get_stock_alerts(
    db: AsyncSession = Depends(get_db),
) -> list[StockAlertResponse]:
    """Alerts for medications that have fallen below their reorder threshold."""
    alerts = await pharmacy_service.get_stock_alerts(db)
    return [StockAlertResponse(**a) for a in alerts]


@router.get(
    "/alerts/expiry",
    dependencies=[Depends(require_permissions(Permission.DRUG_INVENTORY_READ.value))],
)
async def get_expiry_alerts(
    days: int = Query(90, description="Days to expiry"),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Alerts for drug batches expiring within the specified window (default 90 days)."""
    return await pharmacy_service.get_expiry_alerts(db, days=days)

