"""Tenant-bound inpatient command center endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.abdm.availability import require_abdm_enabled
from app.abdm.client import ABDMError
from app.abdm.hip_service import hip_service
from app.abdm.m2_linking import cached_token, verified_patient
from app.core.audit import AuditAction
from app.core.database import get_db
from app.core.dependencies import RateLimiter
from app.core.rbac import Permission as P
from app.core.security import require_permissions
from app.models.patient import Patient
from app.schemas import ipd
from app.services import ipd_service as service
from app.services.ipd_abdm import discharge_reference
from app.services.letterhead import header_for


class IPDRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(
                    422, [{key: err[key] for key in ("loc", "msg", "type")} for err in exc.errors()]
                ) from None

        return handle


router = APIRouter(prefix="/ipd", tags=["Inpatient Command Center"], route_class=IPDRoute)
DB = Annotated[AsyncSession, Depends(get_db)]
Census = Annotated[dict, Depends(require_permissions(P.ADMISSION_READ.value))]
Intake = Annotated[dict, Depends(require_permissions(P.ADMISSION_CREATE.value))]
Transfer = Annotated[dict, Depends(require_permissions(P.ADMISSION_UPDATE.value))]
BedManager = Annotated[dict, Depends(require_permissions(P.BED_MANAGE.value))]
Clinical = Annotated[dict, Depends(require_permissions(P.IPD_CLINICAL_READ.value))]
Ordering = Annotated[dict, Depends(require_permissions(P.PRESCRIPTION_CREATE.value))]
Rounds = Annotated[dict, Depends(require_permissions(P.EMR_CREATE.value))]
Administration = Annotated[dict, Depends(require_permissions(P.IPD_ADMINISTER.value))]
Finance = Annotated[dict, Depends(require_permissions(P.BILLING_READ.value))]
Billing = Annotated[dict, Depends(require_permissions(P.BILLING_UPDATE.value))]
Collector = Annotated[dict, Depends(require_permissions(P.PAYMENT_RECEIVE.value))]
Discharging = Annotated[dict, Depends(require_permissions(P.IPD_DISCHARGE.value))]
Monitor = Annotated[dict, Depends(require_permissions(P.IPD_CLINICAL_READ.value))]
Supplies = Annotated[dict, Depends(require_permissions(P.IPD_SUPPLIES.value))]


@router.get("/beds")
async def beds(db: DB, user: Census):
    return await service.bed_map(db, user["hospital_id"])


@router.get("/clinicians")
async def clinicians(db: DB, user: Rounds):
    return await service.rows(
        db,
        """
        SELECT id,full_name FROM public.users WHERE hospital_id=:hid AND role::text='DOCTOR'
            AND is_active AND NOT is_deleted ORDER BY full_name,id
    """,
        hid=user["hospital_id"],
    )


@router.get("/admission-candidates")
async def candidates(db: DB, user: Intake, patient_id: UUID | None = None):
    return await service.rows(
        db,
        """
        SELECT e.id,p.registration_number,e.department,e.encounter_type,e.status,e.check_in_time
        FROM public.encounters e JOIN public.patients p ON (p.hospital_id,p.id)=(e.hospital_id,e.patient_id)
        WHERE e.hospital_id=:hid AND e.encounter_type::text IN ('OPD','EMERGENCY')
          AND (CAST(:patient AS uuid) IS NULL OR e.patient_id=CAST(:patient AS uuid))
          AND e.status::text IN ('CHECKED_IN','IN_PROGRESS') AND NOT e.is_deleted AND NOT p.is_deleted
          AND NOT EXISTS (SELECT FROM public.admissions a WHERE a.hospital_id=e.hospital_id
                            AND a.patient_id=e.patient_id AND a.status='ADMITTED' AND NOT a.is_deleted)
        ORDER BY e.check_in_time DESC NULLS LAST,e.id LIMIT 100
    """,
        hid=user["hospital_id"],
        patient=patient_id,
    )


@router.post("/admissions", status_code=201, response_model=ipd.AdmissionResult)
async def admit(data: ipd.Admit, db: DB, user: Intake):
    return await service.admit(db, user, data)


@router.post("/admissions/{aid}/transfers", status_code=201, response_model=ipd.MutationResult)
async def transfer(aid: UUID, data: ipd.Transfer, db: DB, user: Transfer):
    return await service.transfer(db, user, aid, data)


@router.put("/beds/{bid}/status", response_model=ipd.MutationResult)
async def bed_status(bid: UUID, data: ipd.BedState, db: DB, user: BedManager):
    return await service.bed_status(db, user, bid, data.status)


@router.put("/beds/{bid}/tariff", response_model=ipd.MutationResult)
async def bed_tariff(bid: UUID, data: ipd.BedTariff, db: DB, user: Billing):
    return await service.set_bed_tariff(db, user, bid, data)


@router.get("/admissions/{aid}", response_model=ipd.AdmissionIdentity)
async def identity(aid: UUID, db: DB, user: Census):
    return await service.admission_identity(db, user["hospital_id"], aid)


@router.get("/admissions/{aid}/bill")
async def bill(aid: UUID, db: DB, user: Finance):
    return await service.ledger(db, user["hospital_id"], aid)


@router.post("/admissions/{aid}/supplies", status_code=201, response_model=ipd.MutationResult)
async def supplies(aid: UUID, data: ipd.Supply, db: DB, user: Supplies):
    return await service.add_supply(db, user, aid, data)


@router.get("/packages")
async def packages(db: DB, user: Intake):
    return await service.rows(
        db,
        """
        SELECT p.id,p.name,p.price,ARRAY(SELECT i.charge_code FROM public.package_inclusions i
            WHERE i.package_id=p.id AND i.hospital_id=p.hospital_id ORDER BY i.charge_code) AS inclusion_codes
        FROM public.care_packages p WHERE p.hospital_id=:hid ORDER BY p.name
    """,
        hid=user["hospital_id"],
    )


@router.post("/packages", status_code=201, response_model=ipd.MutationResult)
async def create_package(data: ipd.PackageCreate, db: DB, user: Billing):
    return await service.configure_package(db, user, data)


@router.put("/charge-tariffs")
async def tariff(data: ipd.ChargeTariff, db: DB, user: Billing):
    return await service.set_tariff(db, user, data)


@router.put("/admissions/{aid}/payer-splits", response_model=ipd.MutationResult)
async def payer_splits(aid: UUID, data: ipd.SplitUpdate, db: DB, user: Billing):
    return await service.set_splits(db, user, aid, data)


@router.post("/admissions/{aid}/payments", status_code=201, response_model=ipd.MutationResult)
async def payment(aid: UUID, data: ipd.PayerPayment, db: DB, user: Collector):
    return await service.record_payment(db, user, aid, data)


@router.put("/admissions/{aid}/preauth", response_model=ipd.MutationResult)
async def update_preauth(aid: UUID, data: ipd.Preauth, db: DB, user: Billing):
    return await service.save_preauth(db, user, aid, data)


@router.get("/admissions/{aid}/preauth")
async def preauth(aid: UUID, db: DB, user: Finance):
    await service.ledger(db, user["hospital_id"], aid)
    return await service.preauth_detail(db, user["hospital_id"], aid)


@router.get("/admissions/{aid}/patient-insurance")
async def patient_insurance(aid: UUID, db: DB, user: Billing):
    case = await service.lock_case(db, user["hospital_id"], aid)
    policy = await db.scalar(select(Patient.insurance_info).where(
        Patient.hospital_id == user["hospital_id"], Patient.id == str(case["patient_id"]),
        Patient.is_deleted.is_(False),
    ))
    return policy


@router.get("/admissions/{aid}/preauth/export")
async def export_preauth(aid: UUID, db: DB, user: Billing):
    """Offer local TPA tracking metadata for a configured payer adapter."""
    result = await service.preauth_detail(db, user["hospital_id"], aid)
    if result is None:
        raise HTTPException(404, "Pre-authorization not found")
    await service.audit(db, user, "IPDPreauthorizationMetadata", result["id"], AuditAction.EXPORT)
    return {
        "resourceType": "Claim",
        "use": "preauthorization",
        "currency": "INR",
        "admission_id": aid,
        "preauthorization": result,
    }


@router.post("/admissions/{aid}/advances", status_code=201)
async def receive_advance(aid: UUID, data: ipd.Advance, db: DB, user: Collector):
    return await service.collect_advance(db, user, aid, data)


@router.post("/admissions/{aid}/advances/{number}/movements", status_code=201)
async def advance_movement(aid: UUID, number: str, data: ipd.AdvanceMovement, db: DB, user: Collector):
    if data.kind == "REFUND" and user["role"] not in {"HOSPITAL_ADMIN", "SUPER_ADMIN"}:
        raise HTTPException(403, "Only an administrator can refund an advance")
    return await service.move_advance(db, user, aid, number, data)


@router.post("/admissions/{aid}/post-final-stay")
async def post_final_stay(aid: UUID, db: DB, user: Billing):
    return await service.settle_stay(db, user, aid, post_only=True)


async def _print_identity(db, hid, aid):
    patient = await service.admission_identity(db, hid, aid)
    patient.update(await service.one(db, """
        SELECT p.date_of_birth, p.gender FROM public.admissions a JOIN public.patients p
        ON (p.hospital_id,p.id)=(a.hospital_id,a.patient_id)
        WHERE a.hospital_id=:hid AND a.id=:aid AND NOT a.is_deleted AND NOT p.is_deleted
    """, "Patient not found", hid=hid, aid=aid))
    patient["header"] = await header_for(db, hid)
    return patient


@router.get("/admissions/{aid}/advances/{number}/pdf")
async def print_advance(aid: UUID, number: str, db: DB, user: Finance):
    from app.services.billing_pdf import advance_pdf

    hid = user["hospital_id"]
    receipt = await service.one(db, """
        SELECT h.name AS hospital,r.receipt_cipher,r.request_id,r.receipt_number,r.amount,r.received_at,r.method,r.depositor
        FROM public.ipd_advances r JOIN public.hospitals h ON h.id=r.hospital_id
        WHERE r.hospital_id=:hid AND r.admission_id=:aid AND r.receipt_number=:number
    """, "Advance receipt not found", hid=hid, aid=aid, number=number)
    patient = await _print_identity(db, hid, aid)
    await service.audit(db, user, "IPDAdvance", receipt["request_id"], AuditAction.PRINT)
    if receipt["receipt_cipher"]:
        import json

        from app.core.encryption import decrypt_field

        receipt["snapshot"] = json.loads(decrypt_field(receipt.pop("receipt_cipher")))
    return Response(advance_pdf(receipt, patient), media_type="application/pdf",
                    headers={"Cache-Control": "private, no-store"})


@router.get("/admissions/{aid}/returns/{number}/pdf")
async def print_return(aid: UUID, number: str, db: DB, user: Finance):
    from app.services.billing_pdf import advance_pdf

    hid = user["hospital_id"]
    receipt = await service.one(db, """
        SELECT h.name AS hospital,m.request_id,m.document_number AS receipt_number,
          m.amount,m.recorded_at AS received_at,r.method,r.depositor,r.receipt_number AS original,
          u.full_name AS cashier
        FROM public.ipd_advance_movements m JOIN public.ipd_advances r
          ON (m.hospital_id,m.advance_id)=(r.hospital_id,r.request_id)
        JOIN public.hospitals h ON h.id=r.hospital_id
        JOIN public.users u ON u.hospital_id=m.hospital_id AND u.id=m.actor_id
        WHERE m.hospital_id=:hid AND r.admission_id=:aid AND m.document_number=:number AND m.kind='REFUND'
    """, "Return not found", hid=hid, aid=aid, number=number)
    patient = await _print_identity(db, hid, aid)
    await service.audit(db, user, "IPDAdvanceMovement", receipt["request_id"], AuditAction.PRINT)
    return Response(advance_pdf(receipt, patient), media_type="application/pdf",
                    headers={"Cache-Control": "private, no-store"})


@router.get("/bills/{bid}/statement/pdf")
async def financial_statement(bid: UUID, db: DB, user: Finance):
    from app.services.billing_pdf import ipd_statement

    hid = user["hospital_id"]
    case = await service.one(db, """
        SELECT c.admission_id,h.name FROM public.ipd_cases c JOIN public.hospitals h ON h.id=c.hospital_id
        WHERE c.bill_id=:bid AND c.hospital_id=:hid
    """, "Inpatient bill not found", hid=hid, bid=bid)
    aid = case["admission_id"]
    bill = await service.ledger(db, hid, aid)
    if str(bill["id"]) != str(bid):
        raise HTTPException(409, "Bill changed. Refresh before printing.")
    patient = await _print_identity(db, hid, aid)
    await service.audit(db, user, "IPDStatement", bid, AuditAction.PRINT)
    return Response(ipd_statement(case["name"], patient, bill), media_type="application/pdf",
                    headers={"Cache-Control": "private, no-store",
                             "Content-Disposition": 'attachment; filename="ipd-statement.pdf"'})


@router.get("/billing-alerts")
async def alerts(db: DB, user: Finance, admission_id: UUID | None = None):
    return await service.rows(
        db,
        """
        SELECT b.bed_number,w.name AS ward,a.preauth_id,p.admission_id,a.threshold,a.created_at,p.approved_amount,p.utilized_amount
        FROM public.ipd_billing_alerts a JOIN public.ipd_insurance_preauths p
          ON (p.hospital_id,p.id)=(a.hospital_id,a.preauth_id)
        JOIN public.admissions v ON (v.hospital_id,v.id)=(p.hospital_id,p.admission_id)
        JOIN public.beds b ON (b.hospital_id,b.id)=(v.hospital_id,v.bed_id)
        JOIN public.wards w ON (w.hospital_id,w.id)=(b.hospital_id,b.ward_id)
        WHERE p.hospital_id=:hid AND v.status='ADMITTED'
          AND (CAST(:aid AS uuid) IS NULL OR p.admission_id=:aid)
        ORDER BY a.created_at DESC,a.threshold DESC LIMIT 100
    """,
        hid=user["hospital_id"], aid=admission_id,
    )


@router.get("/admissions/{aid}/prescription-items")
async def medication_options(aid: UUID, db: DB, user: Clinical):
    return await service.dose_options(db, user["hospital_id"], aid)


@router.get("/admissions/{aid}/emar")
async def emar(aid: UUID, db: DB, user: Clinical):
    return await service.doses(db, user["hospital_id"], aid)


@router.post("/admissions/{aid}/emar", status_code=201, response_model=ipd.MutationResult)
async def dose_schedule(aid: UUID, data: ipd.DoseSchedule, db: DB, user: Ordering):
    return await service.schedule_dose(db, user, aid, data)


@router.post("/emar/{sid}/administrations", status_code=201, response_model=ipd.MutationResult)
async def dose_administration(sid: UUID, data: ipd.DoseRecord, db: DB, user: Administration):
    return await service.administer(db, user, sid, data)


@router.get("/admissions/{aid}/ot")
async def ot(aid: UUID, db: DB, user: Clinical):
    return await service.surgeries(db, user["hospital_id"], aid)


@router.post("/admissions/{aid}/ot", status_code=201, response_model=ipd.MutationResult)
async def schedule_ot(aid: UUID, data: ipd.Surgery, db: DB, user: Rounds):
    return await service.schedule_surgery(db, user, aid, data)


@router.put("/ot/{sid}/status", response_model=ipd.MutationResult)
async def transition_ot(sid: UUID, data: ipd.SurgeryState, db: DB, user: Rounds):
    return await service.surgery_state(db, user, sid, data.status)


@router.post(
    "/icu/telemetry",
    status_code=201,
    response_model=ipd.MutationResult,
    dependencies=[Depends(RateLimiter(times=300, seconds=60))],
)
async def ingest(data: ipd.Telemetry, db: DB, user: Monitor):
    required = P.IPD_MONITOR_INGEST if data.source == "MONITOR_INGEST" else P.IPD_VITALS_RECORD
    if required.value not in user["permissions"]:
        raise HTTPException(403, "This account cannot submit readings from the selected source")
    return await service.record_telemetry(db, user, data)


@router.get("/admissions/{aid}/icu")
async def readings(aid: UUID, db: DB, user: Clinical):
    return await service.telemetry_history(db, user["hospital_id"], aid)


@router.get("/discharge-templates")
async def discharge_templates(db: DB, user: Clinical):
    return await service.templates(db, user["hospital_id"])


@router.put("/discharge-templates", response_model=ipd.MutationResult)
async def configure_template(data: ipd.DischargeTemplate, db: DB, user: Discharging):
    return await service.save_template(db, user, data)


@router.get("/admissions/{aid}/discharge")
async def discharge_draft(aid: UUID, db: DB, user: Clinical):
    return await service.discharge_draft(db, user["hospital_id"], aid)


@router.post("/admissions/{aid}/settlement", response_model=ipd.MutationResult)
async def close_bill(aid: UUID, db: DB, user: Billing):
    return await service.settle_stay(db, user, aid)


@router.post("/admissions/{aid}/reopen", response_model=ipd.MutationResult)
async def reopen(aid: UUID, db: DB, user: Billing):
    return await service.reopen_stay(db, user, aid)


@router.post("/admissions/{aid}/discharge", status_code=201, response_model=ipd.MutationResult)
async def discharge(aid: UUID, data: ipd.Discharge, db: DB, user: Discharging):
    return await service.finalize_discharge(db, user, aid, data)


@router.post("/admissions/{aid}/abdm/link", dependencies=[Depends(require_abdm_enabled)])
async def link_discharge(
    aid: UUID,
    data: ipd.DischargeLink,
    db: DB,
    user: Annotated[
        dict, Depends(require_permissions(P.ABDM_LINK.value, P.IPD_CLINICAL_READ.value))
    ],
):
    patient, reference = await discharge_reference(db, user["hospital_id"], aid)
    try:
        await verified_patient(db, str(patient.id), patient.abha_address)
        result = await hip_service.hip_add_care_contexts(
            patient_id=str(patient.id),
            abha_address=patient.abha_address,
            care_contexts=[{"referenceNumber": reference, "display": "Inpatient discharge summary"}],
            link_access_token=await cached_token(patient),
            user_id=user["user_id"],
            hi_type="DischargeSummary",
        )
    except ABDMError as exc:
        raise HTTPException(status_code=exc.http_status or 400, detail=exc.message) from exc
    await service.audit(db, user, "IPDDischargeLink", aid, AuditAction.EXPORT)
    return {"request_id": result["request_id"], "status": result["status"]}
