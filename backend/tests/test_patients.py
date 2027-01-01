"""Patient registration, tenant-bound lookup and private photo tests."""

import os
from datetime import date
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import asyncpg
import pytest
from app.api.v1 import patients
from app.core.config import get_settings
from app.schemas.patient import PatientCreate, age_at, months_before, registration_date
from httpx import AsyncClient
from PIL import Image
from pydantic import ValidationError

OWNER = os.environ.get("STAGE1_OWNER_URL")
BASE = "/api/v1/patients"


def patient_data(**overrides):
    return {
        "first_name": "Synthetic", "last_name": "Registry", "gender": "MALE",
        "phone": "9876543210", "state": "Karnataka", "district": "Bengaluru",
        "date_of_birth": "1995-04-20", "privacy_consent": True, **overrides,
    }


def test_age_month_end_and_estimate_validation():
    assert months_before(date(2025, 3, 31), 1) == date(2025, 2, 28)
    assert age_at(date(2024, 2, 29), date(2025, 2, 28), "YEARS") == 1
    baby = PatientCreate.model_validate(patient_data(date_of_birth=None, age=2, age_unit="MONTHS"))
    assert baby.date_of_birth == months_before(registration_date(), 2)
    assert baby.date_of_birth_estimated is True
    with pytest.raises(ValidationError, match="do not match"):
        PatientCreate.model_validate(patient_data(age=1, age_unit="DAYS"))


async def test_patient_registration_validation(async_client: AsyncClient):
    response = await async_client.post(BASE + "/", json=patient_data(gender="INVALID", phone="123"))
    assert response.status_code in (401, 403, 422)


async def test_patient_registration_authenticated(auth_client: AsyncClient):
    response = await auth_client.post(BASE + "/", json=patient_data())
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["id"] and data["registration_number"].startswith("UHID-")
    assert data["uhid"] == data["registration_number"]
    assert data["notifications_enabled"] is False
    for update in (
        {"privacy_consent": False}, {"pan_number": "INVALID_PRIVATE"},
        {"date_of_birth": "1995-04-20", "age": 1},
    ):
        denied = await auth_client.post(BASE + "/", json=patient_data(**update))
        assert denied.status_code == 422, denied.text
        assert "INVALID_PRIVATE" not in denied.text and '"input"' not in denied.text


@pytest.mark.skipif(not OWNER, reason="Requires disposable PostgreSQL and Redis")
async def test_complete_registration_encryption_and_search(auth_client: AsyncClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "ABDM_ENABLED", True)
    payload = patient_data(
        salutation="Dr", middle_name="Case", landline_number="08022222222", pan_number="ABCDE1234F",
        date_of_birth="1950-04-20", membership_scheme="Senior Citizen (10%)", marital_status="Married", is_dialysis_patient=True,
        email="registry@example.org", notifications_enabled=True, notification_channels=["EMAIL"],
        emergency_contact_name="Synthetic relative", emergency_contact_phone="9123456781",
        emergency_details={"relationship": "Sibling", "alternate_phone": "9123456782"},
        guarantor_info={"name": "Synthetic guarantor", "phone": "9123456783"},
        insurance_info={"insurer_name": "Test Insurer", "policy_number": "SYNTHETIC-POLICY", "sum_insured": "1000.00"},
        permanent_address={"address_line1": "Synthetic residence", "state": "Karnataka", "pincode": "560001"},
        additional_demographics={"ethnicity": "Unspecified synthetic"}, abha_address=f"{uuid4().hex}@abdm",
        abha_id=str(uuid4().int)[:14],
    )
    assert (await auth_client.post(BASE + "/", json=payload)).status_code == 409
    response = await auth_client.post(BASE + "/", json={k: v for k, v in payload.items() if not k.startswith("abha_")})
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["pan_number"] == payload["pan_number"] and record["country"] == "India"
    assert Decimal(record["membership_discount_percent"]) == 10
    assert record["is_dialysis_patient"] is True and record["notification_channels"] == ["EMAIL"]
    assert record["guarantor_info"]["phone"] == "9123456783"
    assert record["permanent_address"]["pincode"] == "560001"
    detail = await auth_client.get(BASE + "/" + record["id"] + "/registration")
    assert detail.json()["insurance_info"]["policy_number"] == "SYNTHETIC-POLICY"

    owner = await asyncpg.connect(OWNER)
    try:
        # A pre-existing mapping is searchable even though staff cannot assert KYC on registration.
        await owner.execute("UPDATE patients SET abha_id=$1,abha_address=$2 WHERE id=$3",
                            payload["abha_id"], payload["abha_address"], record["id"])
        for row in await owner.fetch("""
            SELECT phone,pan_number,landline_number,emergency_contact_phone,
                   guarantor_info #>> '{}' AS guarantor,insurance_info #>> '{}' AS insurance,
                   emergency_details #>> '{}' AS emergency
            FROM public.patients WHERE id=$1
        """, record["id"]):
            assert all(value.startswith("v1:") for value in row.values())
        assert await owner.fetchval("""
            SELECT EXISTS(SELECT FROM public.consents WHERE patient_id=$1
              AND consent_type='DATA_PROCESSING' AND consent_artifact_id='patient-registration-v1')
        """, record["id"])
        await owner.execute("UPDATE public.patients SET phone_search_hash=NULL WHERE id=$1", record["id"])
    finally:
        await owner.close()

    for term in (record["uhid"], "Synth Reg", "+91 98765 43210", payload["abha_id"], payload["abha_address"]):
        found = await auth_client.post(BASE + "/search", json={"query": term})
        assert found.status_code == 200, found.text
        results = found.json()["items"]
        assert [p["id"] for p in results] == [record["id"]]
        assert "pan_number" not in results[0] and "insurance_info" not in results[0]
    changed = await auth_client.put(BASE + "/" + record["id"], json={"phone": "9991234567"})
    assert changed.status_code == 200
    assert (await auth_client.post(BASE + "/search", json={"phone": payload["phone"]})).json()["total"] == 0
    assert (await auth_client.post(BASE + "/search", json={"phone": "9991234567"})).json()["total"] == 1

    monkeypatch.setattr(get_settings(), "ABDM_ENABLED", False)
    assert (await auth_client.post(BASE + "/search", json={"query": payload["abha_address"]})).status_code == 403
    assert (await auth_client.get(BASE + "/" + record["id"])).json()["abha_id"] is None


async def test_photo_magic_bytes_and_private_storage(auth_client: AsyncClient, monkeypatch):
    class PrivateStorage:
        key = ""

        async def ensure_private(self):
            return None

        async def put_object(self, key, content, content_type, *, overwrite):
            assert content.startswith(b"\xff\xd8\xff") and content_type == "image/jpeg" and overwrite
            self.key = key

        async def signed_url(self, key, expires_in, **options):
            assert key == self.key and expires_in == 120 and options["content_type"] == "image/jpeg"
            return "https://storage.example.org/private-test-url"

    storage = PrivateStorage()
    monkeypatch.setattr(patients, "get_storage_provider", lambda: storage)
    response = await auth_client.post(BASE + "/", json=patient_data())
    assert response.status_code == 201, response.text
    patient_id = response.json()["id"]
    endpoint = f"{BASE}/{patient_id}/photo"
    bad = await auth_client.post(endpoint, files={"file": ("fake.jpg", b"<script>", "image/jpeg")})
    assert bad.status_code == 415 and not storage.key
    limit = await auth_client.post(endpoint, files={"file": ("large.png", b"x" * (2*1024*1024+1), "image/png")})
    assert limit.status_code == 413
    output = BytesIO()
    Image.new("RGB", (20, 20)).save(output, "PNG")
    photo = await auth_client.post(endpoint, files={"file": ("sample.png", output.getvalue(), "image/png")})
    assert photo.status_code == 200, photo.text
    assert storage.key.endswith("/patients/" + patient_id + "/portrait.jpg")
    assert (await auth_client.get(endpoint)).json()["expires_in"] == 120


@pytest.mark.skipif(not OWNER, reason="Requires disposable PostgreSQL and Redis")
async def test_share_autofill_is_consumed_by_registration(auth_client, monkeypatch):
    from app.services.patient_registration_share import remember_demographics

    monkeypatch.setattr(get_settings(), "ABDM_ENABLED", True)
    actor = (await auth_client.get("/api/v1/auth/me")).json()
    owner = await asyncpg.connect(OWNER)
    address = f"{uuid4().hex}@abdm"
    abha_number = str(uuid4().int)[:14]
    try:
        hid = await owner.fetchval("SELECT hospital_id FROM users WHERE id=$1", actor["id"])
        await owner.execute("UPDATE hospitals SET abdm_env='PRODUCTION', hip_id='TEST' WHERE id=$1", hid)
        profile = await owner.fetchval("""
            INSERT INTO abdm_share_profiles(hospital_id,request_id,hip_id,token_number,abha_number,
                abha_address,patient_name,gender,expires_at,source_mode)
            VALUES($1,$2,'TEST','TEST-01',$3,$4,'Synthetic Registry','M',now()+interval '30 minutes','PRODUCTION')
            RETURNING id
        """, hid, uuid4().hex, abha_number, address)
        await remember_demographics(str(hid), str(profile), {
            "yearOfBirth": "1995", "monthOfBirth": "4", "dayOfBirth": "20",
            "address": "Synthetic street", "state": "Karnataka", "district": "Bengaluru",
        }, "+91 9876543210")
        lookup = await auth_client.post(BASE + "/registration-shares/lookup", json={"abha_address": address})
        assert lookup.status_code == 200, lookup.text
        autofill = lookup.json()
        assert autofill["share_profile_id"] == str(profile)
        assert autofill["fields"]["date_of_birth"] == "1995-04-20"
        assert autofill["fields"]["phone"] == "9876543210"
        assert autofill["fields"]["address_line1"] == "Synthetic street"
        result = await auth_client.post(BASE + "/", json=patient_data(
            **autofill["fields"], share_profile_id=autofill["share_profile_id"]
        ))
        assert result.status_code == 201, result.text
        assert (await auth_client.post(BASE + "/registration-shares/lookup", json={"share_id": str(profile)})).status_code == 404
    finally:
        await owner.close()


@pytest.mark.skipif(not OWNER, reason="Requires disposable PostgreSQL and Redis")
async def test_membership_rate_is_snapshotted_on_consultation(auth_client):
    patient = await auth_client.post(BASE + "/", json=patient_data(date_of_birth="1950-04-20", membership_scheme="Senior Citizen (10%)"))
    assert patient.status_code == 201, patient.text
    doctor = await auth_client.post("/api/v1/auth/register", json={
        "email": f"{uuid4().hex}@example.org", "password": "SyntheticOnly-Secure-2026",
        "full_name": "Synthetic Doctor", "role": "DOCTOR", "department": "General Medicine (Internal Medicine)",
    })
    assert doctor.status_code == 201, doctor.text
    tariff = await auth_client.put("/api/v1/billing/tariffs", json={
        "service_code": "OPD:CONSULTATION", "service_name": "Synthetic consultation",
        "category": "OPD_CONSULT", "unit_price": "100.00",
    })
    assert tariff.status_code == 200, tariff.text
    visit = await auth_client.post("/api/v1/encounters/", json={
        "patient_id": patient.json()["id"], "doctor_id": doctor.json()["id"],
        "department": "General Medicine (Internal Medicine)", "encounter_type": "OPD",
    })
    assert visit.status_code == 201, visit.text
    url = "/api/v1/encounters/" + visit.json()["id"]
    assert (await auth_client.post(url + "/start")).status_code == 200
    assert (await auth_client.post(url + "/complete")).status_code == 200
    bills = (await auth_client.get("/api/v1/billing/bills")).json()["items"]
    assert len(bills) == 1
    assert Decimal(bills[0]["discount_amount"]) == 10
    assert Decimal(bills[0]["total_amount"]) == 90
    updated = await auth_client.put(BASE + "/" + patient.json()["id"], json={"membership_scheme": "General (0%)"})
    assert updated.status_code == 200
    assert Decimal((await auth_client.get("/api/v1/billing/bills/" + bills[0]["id"])).json()["total_amount"]) == 90


def test_senior_boundary_and_estimates():
    cutoff = months_before(registration_date(), 720)
    senior = {"membership_scheme": "Senior Citizen (10%)"}
    assert PatientCreate.model_validate(patient_data(date_of_birth=cutoff, **senior))
    for details in ({"date_of_birth": date.fromordinal(cutoff.toordinal()+1)},
                    {"date_of_birth": None, "age": 70}, {"date_of_birth": "1998-05-20"}):
        with pytest.raises(ValidationError, match="Senior discount"):
            PatientCreate.model_validate(patient_data(**details, **senior))


@pytest.mark.skipif(not OWNER, reason="Requires disposable PostgreSQL and Redis")
async def test_scheme_edit_and_dob_correction(auth_client):
    senior = {"membership_scheme": "Senior Citizen (10%)"}
    assert (await auth_client.post(BASE+"/", json=patient_data(**senior))).status_code == 422
    created = await auth_client.post(BASE+"/", json=patient_data())
    url = BASE+"/"+created.json()["id"]
    assert (await auth_client.put(url, json=senior)).status_code == 422
    approved = await auth_client.put(url, json={**senior, "date_of_birth": "1950-02-01"})
    assert Decimal(approved.json()["membership_discount_percent"]) == 10
    assert (await auth_client.put(url, json={"date_of_birth": "1998-05-20"})).status_code == 422
    owner = await asyncpg.connect(OWNER)
    try:
        await owner.execute("UPDATE patients SET date_of_birth='1998-05-20' WHERE id=$1", created.json()["id"])
        legacy = (await auth_client.get(url)).json()
        assert legacy["membership_review_required"] and legacy["membership_scheme"] == "General (0%)"
        assert Decimal(legacy["membership_discount_percent"]) == 0
    finally:
        await owner.close()


@pytest.mark.skipif(not OWNER, reason="Requires disposable PostgreSQL and Redis")
async def test_staff_approval(auth_client):
    email = f"{uuid4().hex}@example.org"
    staff = await auth_client.post("/api/v1/staff", json={
        "full_name": "Synthetic Registry", "department": "General Medicine (Internal Medicine)",
        "category": "DOCTOR", "staff_code": "D-01", "password": "TestStrongPassword1!", "email": email,
    })
    assert staff.status_code == 201, staff.text
    payload = patient_data(email=email, membership_scheme="Staff (25%)", staff_discount_code="D-01")
    assert (await auth_client.post(BASE+"/", json=payload)).status_code == 422
    payload["approve_staff_discount"] = True
    for mismatch in ({"staff_discount_code": "wrong"}, {"last_name": "Different"}, {"email": "no@example.org"}):
        assert (await auth_client.post(BASE+"/", json={**payload, **mismatch})).status_code == 422
    result = await auth_client.post(BASE+"/", json=payload)
    assert result.status_code == 201, result.text
    assert Decimal(result.json()["membership_discount_percent"]) == 25
    assert (await auth_client.post(BASE+"/", json=payload)).status_code == 409
    owner = await asyncpg.connect(OWNER)
    try:
        await owner.execute("UPDATE users SET is_active=false WHERE id=$1", staff.json()["id"])
        url = BASE+"/"+result.json()["id"]
        inactive = (await auth_client.get(url)).json()
        assert inactive["membership_review_required"] and Decimal(inactive["membership_discount_percent"]) == 0
        assert (await auth_client.post(BASE+"/", json=payload)).status_code == 422
    finally:
        await owner.close()



async def test_generated_uhid_collision(auth_client, monkeypatch):
    first = "UHID-" + uuid4().hex
    second = "UHID-" + uuid4().hex
    values = iter([first, first, second])
    from importlib import import_module

    monkeypatch.setattr(import_module("app.services.patient_service"), "generate_uhid", lambda: next(values))
    for expected in (first, second):
        response = await auth_client.post(BASE + "/", json=patient_data())
        assert response.status_code == 201
        assert response.json()["registration_number"] == expected


async def test_explicit_no_mobile_registration_and_later_update(auth_client: AsyncClient):
    data = patient_data(phone=None, last_name="Withoutmobile")
    assert (await auth_client.post(BASE + "/", json=data)).status_code == 422
    data["no_mobile"] = True
    for invalid in ({"phone": "9876543210"}, {"notifications_enabled": True, "notification_channels": ["SMS"]}):
        assert (await auth_client.post(BASE + "/", json={**data, **invalid})).status_code == 422
    result = await auth_client.post(BASE + "/", json=data)
    assert result.status_code == 201
    record = result.json()
    assert record["phone"] is None
    for query in ("withoutmob", "Synthetic Withoutmobile", record["registration_number"]):
        matches = (await auth_client.post(BASE + "/search", json={"query": query})).json()["items"]
        assert [item["id"] for item in matches] == [record["id"]]
    url = BASE + "/" + record["id"]
    opt = {"notifications_enabled": True, "notification_channels": ["WHATSAPP"]}
    assert (await auth_client.put(url, json=opt)).status_code == 422
    assert (await auth_client.put(url, json={"phone": "9991234567"})).status_code == 200
    matches = (await auth_client.post(BASE + "/search", json={"query": "9991234567"})).json()["items"]
    assert any(item["id"] == record["id"] for item in matches)
