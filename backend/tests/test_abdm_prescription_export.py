"""Exercise the HIP prescription exporter with synthetic rows and stubbed I/O."""

import json
from datetime import UTC, date, datetime, timedelta
from importlib import import_module
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4
from xml.etree.ElementTree import fromstring

import pytest
from app.abdm.client import ABDMClient, ABDMError
from app.abdm.config import ABDMMode, ABDMSettings
from app.abdm.hip_service import HIPService
from app.core.tenant_context import current_hospital
from app.models.abdm import ABDMCareContextLink
from app.models.clinical import Prescription, PrescriptionItem, PrescriptionStatus
from app.models.encounter import Encounter, EncounterStatus, EncounterType
from app.models.patient import Gender, Patient
from app.models.tenant import Hospital
from app.models.user import User
from sqlalchemy.ext.asyncio import AsyncSession


def stub_session(rows: dict) -> AsyncMock:
    def result(statement):
        return rows.get(statement.column_descriptions[0]["entity"], [])

    db = AsyncMock(spec=AsyncSession)
    db.scalar.side_effect = lambda statement: next(iter(result(statement)), None)
    db.scalars.side_effect = lambda statement: Mock(all=Mock(return_value=result(statement)))
    return db


@pytest.fixture
def opd_rows() -> dict:
    hospital = Hospital(id=str(uuid4()), name="Synthetic Hospital", hfr_facility_id="SYNTHETIC-HFR")
    patient = Patient(id=str(uuid4()), first_name="Synthetic", last_name="Patient", gender=Gender.FEMALE,
                      date_of_birth=date(2000, 1, 1), abha_id=None, abha_kyc_status="VERIFIED", abha_verified_at=datetime.now(UTC), hospital_id=hospital.id,
                      registration_number="SYNTHETIC-UHID-01", abha_address="synthetic@sbx")
    attending, prescriber = [User(id=str(uuid4()), full_name=name, registration_number=registration,
                                hospital_id=hospital.id) for name, registration in (
        ("Synthetic Attending", "SYN-ATT"), ("Synthetic Prescriber", "SYN-RX"),
    )]
    now = datetime(2026, 1, 5, 9, 15, tzinfo=UTC)
    visit = Encounter(id=str(uuid4()), patient_id=patient.id, doctor_id=attending.id, hospital_id=hospital.id,
                      created_at=now, status=EncounterStatus.COMPLETED, encounter_type=EncounterType.OPD)
    prescriptions = [Prescription(
        id=str(uuid4()), encounter_id=visit.id, hospital_id=hospital.id, doctor_id=doctor.id,
        status=PrescriptionStatus.SIGNED, signed_at=now,
        items=[PrescriptionItem(id=str(uuid4()), hospital_id=hospital.id, drug_name=f"Synthetic Item {index}",
                                quantity=3, route="Oral", is_substitutable=False,
                                dosage="1 tablet", frequency="Once daily", duration_days=3,
                                is_deleted=False, snomed_ct_code="123456", meal_timing=["After food"])],
    ) for index, doctor in enumerate((prescriber, attending))]
    return {Hospital: [hospital], Patient: [patient], User: [attending, prescriber], Encounter: [visit],
            Prescription: prescriptions, ABDMCareContextLink: [str(uuid4())]}


@pytest.fixture
def transfer_consent(opd_rows, monkeypatch):
    # This unit fixture has no SQL registry. The mounted M2 journey verifies registry access.
    monkeypatch.setattr("app.abdm.m4_evidence.require_exchange", AsyncMock())
    from tests.gateway_fixtures import install_trust
    install_trust(monkeypatch)
    hospital = opd_rows[Hospital][0]
    patient = opd_rows[Patient][0]
    visit = opd_rows[Encounter][0]
    token = current_hospital.set({"hospital_id": hospital.id, "hip_id": "SYNTHETIC-HIP", "abdm_env": "SANDBOX"})
    try:
        yield {
            "status": "GRANTED", "role": "HIP", "signature_verified": True, "hospital_id": hospital.id,
            "hip_id": "SYNTHETIC-HIP", "hiu_id": "EXPORT-HIU", "patient_abha": patient.abha_address, "hi_types": ["Prescription"],
            "care_contexts": [{"careContextReference": visit.id}], "date_from": visit.created_at - timedelta(days=1),
            "date_to": visit.created_at + timedelta(days=1), "data_erase_at": datetime.now(UTC) + timedelta(days=1),
        }
    finally:
        current_hospital.reset(token)


def references(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "reference":
                yield value
            else:
                yield from references(value)
    elif isinstance(node, list):
        for child in node:
            yield from references(child)


async def test_prescriptions_resolve_to_each_actual_prescriber(opd_rows):
    async with ABDMClient(ABDMSettings(abdm_env=ABDMMode.SANDBOX)) as client:
        bundles = await HIPService(client)._build_fhir_bundles_for_context(
            stub_session(opd_rows), opd_rows[Encounter][0].id, ["Prescription"],
        )

    assert len(bundles) == 2
    people = {user.id: user for user in opd_rows[User]}
    for bundle, rx in zip(bundles, opd_rows[Prescription], strict=True):
        entries = {entry["fullUrl"]: entry["resource"] for entry in bundle["entry"]}
        assert len(entries) == len(bundle["entry"])
        assert all(UUID(key.removeprefix("urn:uuid:")) for key in entries)
        assert set(references(bundle)).issubset(entries)
        composition = bundle["entry"][0]["resource"]
        assert composition["resourceType"] == "Composition"
        author = composition["author"][0]["reference"]
        assert entries[author]["id"] == rx.doctor_id
        assert entries[author]["name"][0]["text"] == people[rx.doctor_id].full_name
        assert entries[author]["identifier"][0]["value"] == people[rx.doctor_id].registration_number
        assert composition["author"][0]["type"] == "Practitioner"
        for practitioner in (r for r in entries.values() if r["resourceType"] == "Practitioner"):
            assert practitioner["identifier"][0]["type"]["coding"][0] == {
                "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                "code": "MD", "display": "Medical License number",
            }
        assert composition["date"] == rx.signed_at.isoformat()
        patient = entries[composition["subject"]["reference"]]
        assert patient["id"] == opd_rows[Patient][0].id
        assert patient["identifier"][0] == {
            "system": f"https://hms.local/hospitals/{opd_rows[Hospital][0].id}/identifiers/uhid",
            "value": opd_rows[Patient][0].registration_number,
            "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                                 "code": "MR", "display": "Medical record number"}]},
        }
        organization = entries[composition["custodian"]["reference"]]
        assert organization["identifier"][0]["value"] == opd_rows[Hospital][0].hfr_facility_id
        assert organization["identifier"][0]["type"]["coding"][0] == {
            "system": "http://terminology.hl7.org/CodeSystem/v2-0203",
            "code": "PRN", "display": "Provider number",
        }
        encounter = entries[composition["encounter"]["reference"]]
        assert encounter["id"] == rx.encounter_id
        assert entries[encounter["participant"][0]["individual"]["reference"]]["id"] == opd_rows[Encounter][0].doctor_id
        medication_ref = composition["section"][0]["entry"][0]
        assert medication_ref["type"] == "MedicationRequest"
        medication = entries[medication_ref["reference"]]
        assert medication["id"] == rx.items[0].id
        assert medication["requester"]["reference"] == author
        assert medication["medicationCodeableConcept"]["text"] == rx.items[0].drug_name
        assert medication["authoredOn"] == rx.signed_at.isoformat()


async def test_prescription_narratives_are_readable_and_escape_record_text(opd_rows):
    patient = opd_rows[Patient][0]
    patient.first_name = "Synthetic <Tag> & Example"
    rx = opd_rows[Prescription][0]
    rx.items[0].instructions = "After water <test> & rest"
    opd_rows[Prescription] = [rx]
    async with ABDMClient(ABDMSettings(abdm_env=ABDMMode.SANDBOX)) as client:
        bundle, = await HIPService(client)._build_fhir_bundles_for_context(
            stub_session(opd_rows), opd_rows[Encounter][0].id, ["Prescription"],
        )

    summaries = {}
    for entry in bundle["entry"]:
        resource = entry["resource"]
        assert resource["text"]["status"] == "generated"
        xhtml = fromstring(resource["text"]["div"])
        ns = "{http://www.w3.org/1999/xhtml}"
        assert xhtml.tag == ns + "div"
        assert {element.tag for element in xhtml.iter()} <= {ns + tag for tag in ("div", "p", "ul", "li")}
        summaries[(resource["resourceType"], resource["id"])] = " ".join(xhtml.itertext())

    composition = bundle["entry"][0]["resource"]
    prescription = summaries[("Composition", composition["id"])]
    assert f"{patient.first_name} {patient.last_name}" in prescription
    assert patient.registration_number in prescription
    assert "Prescribing practitioner: Synthetic Prescriber" in prescription
    assert "Facility: Synthetic Hospital" in prescription
    for expected in (rx.items[0].drug_name, "1 tablet Once daily for 3 days", "After food", rx.items[0].instructions):
        assert expected in prescription
        assert expected in summaries[("MedicationRequest", rx.items[0].id)]
    visit = opd_rows[Encounter][0]
    assert "Attending practitioner: Synthetic Attending" in summaries[("Encounter", visit.id)]


@pytest.mark.parametrize("mode", [ABDMMode.SANDBOX, ABDMMode.PRODUCTION])
@pytest.mark.parametrize("missing_model", [Encounter, Patient, Hospital, Prescription, User])
async def test_live_export_when_required_records_are_missing(mode, missing_model, opd_rows):
    ref = opd_rows[Encounter][0].id
    opd_rows[missing_model] = []
    async with ABDMClient(ABDMSettings(abdm_env=mode)) as client:
        with pytest.raises(ABDMError, match="Required encounter records are unavailable") as error:
            await HIPService(client)._build_fhir_bundles_for_context(stub_session(opd_rows), ref, ["Prescription"])
        assert error.value.http_status == 404


@pytest.mark.parametrize("mode", [ABDMMode.SANDBOX, ABDMMode.PRODUCTION])
@pytest.mark.parametrize(("model", "index", "field"), [
    (Patient, 0, "registration_number"),
    (Hospital, 0, "hfr_facility_id"),
    (User, 0, "registration_number"),  # Encounter's attending doctor
    (User, 1, "registration_number"),  # The actual prescriber
])
async def test_live_prescription_export_requires_real_identifiers(mode, model, index, field, opd_rows):
    setattr(opd_rows[model][index], field, "   ")
    async with ABDMClient(ABDMSettings(abdm_env=mode)) as client:
        with pytest.raises(ABDMError) as error:
            await HIPService(client)._build_fhir_bundles_for_context(
                stub_session(opd_rows), opd_rows[Encounter][0].id, ["Prescription"],
            )
    assert (error.value.http_status, error.value.error_code) == (422, "ABDM-FHIR-IDENTIFIER")


async def test_only_mock_builds_a_demo_for_an_unknown_care_context():
    db = stub_session({})
    async with ABDMClient(ABDMSettings(abdm_env=ABDMMode.MOCK)) as client:
        bundles = await HIPService(client)._build_fhir_bundles_for_context(db, "DEMO-OPD", ["Prescription"])
    assert len(bundles) == 1
    assert bundles[0]["entry"][0]["resource"]["resourceType"] == "Composition"
    db.scalar.assert_not_awaited()


async def test_live_export_rejects_missing_consent_and_never_pushes_a_missing_prescription(
    monkeypatch, opd_rows, transfer_consent,
):
    opd_rows[Prescription] = []
    db = stub_session(opd_rows)
    async with ABDMClient(ABDMSettings(abdm_env=ABDMMode.SANDBOX)) as client:
        service = HIPService(client)
        gateway = AsyncMock()
        load_consent = AsyncMock(return_value=None)
        monkeypatch.setattr(client, "record_transaction", AsyncMock())
        monkeypatch.setattr(client, "_make_request", gateway)
        monkeypatch.setattr(service, "_load_consent_artefact", load_consent)
        inbound = {"hiRequest": {"consent": {"id": "synthetic-consent"}}}

        with pytest.raises(ABDMError) as denied:
            await service.on_data_request(db, inbound)
        assert denied.value.http_status == 403
        gateway.assert_not_awaited()

        load_consent.return_value = transfer_consent
        with pytest.raises(ABDMError) as missing_recipient:
            await service.on_data_request(db, inbound)
        assert missing_recipient.value.http_status == 422
        gateway.assert_not_awaited()

        inbound["hiRequest"].update(dateRange={"from": transfer_consent["date_from"].isoformat(),
                                              "to": transfer_consent["date_to"].isoformat()},
                                    dataPushUrl="https://stub.invalid/receive",
                                    keyMaterial={"dhPublicKey": {"keyValue": "stub"}, "nonce": "stub"})
        with pytest.raises(ABDMError) as missing_rx:
            await service.on_data_request(db, inbound)
        assert missing_rx.value.http_status == 404
        gateway.assert_not_awaited()


async def test_hip_transfer_encrypts_only_the_requested_prescriptions(monkeypatch, opd_rows, transfer_consent):
    ref = opd_rows[Encounter][0].id
    from app.abdm.fidelius import generate_ephemeral_keypair
    recipient = generate_ephemeral_keypair().to_key_material()
    async def checkpoint(txn, step, fingerprint, send):
        await send()
    monkeypatch.setattr("app.abdm.m2_delivery.checkpoint", checkpoint)
    outbound = AsyncMock()
    encryption = Mock(side_effect=lambda **kwargs: ("ciphertext-stub", kwargs["sender_keypair"]))
    monkeypatch.setattr(import_module("app.abdm.m2_delivery"), "encrypt_fhir_bundle", encryption)
    async with ABDMClient(ABDMSettings(abdm_env=ABDMMode.SANDBOX)) as client:
        service = HIPService(client)
        monkeypatch.setattr(client, "record_transaction", AsyncMock())
        monkeypatch.setattr(client, "_make_request", outbound)
        monkeypatch.setattr(service, "_load_consent_artefact", AsyncMock(return_value=transfer_consent))
        result = await service.on_data_request(stub_session(opd_rows), {"hiRequest": {
            "consent": {"id": "synthetic-consent"}, "dataPushUrl": "https://stub.invalid/receive",
            "keyMaterial": recipient, "dateRange": {"from": transfer_consent["date_from"].isoformat(),
                                                   "to": transfer_consent["date_to"].isoformat()},
        }})

    assert result["bundles_pushed"] == encryption.call_count == 2
    for call, rx in zip(encryption.call_args_list, opd_rows[Prescription], strict=True):
        bundle = json.loads(call.kwargs["plaintext_json"])
        composition = bundle["entry"][0]["resource"]
        included = {entry["fullUrl"]: entry["resource"] for entry in bundle["entry"]}
        assert included[composition["author"][0]["reference"]]["id"] == rx.doctor_id
        assert set(references(bundle)) <= included.keys()
        assert call.kwargs["receiver_key_material"] == recipient
    entries = [call.kwargs["data"]["entries"][0] for call in outbound.await_args_list[1:3]]
    assert [entry["content"] for entry in entries] == ["ciphertext-stub", "ciphertext-stub"]
    assert {entry["careContextReference"] for entry in entries} == {ref}
    assert outbound.await_args_list[3].kwargs["data"]["notification"]["statusNotification"]["sessionStatus"] == "TRANSFERRED"
