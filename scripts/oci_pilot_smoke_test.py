"""OCI Pilot demo. Default checks are read-only apart from login/logout and audit.
--prepare creates a dedicated synthetic hospital. --exercise appends synthetic
visits to that hospital only. Do not use a real person's account as a test user.
"""

import argparse
import asyncio
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from time import perf_counter
from urllib.parse import quote
from uuid import uuid4

import httpx

PILOT = "https://hms-demo-pilot.duckdns.org"
ZONE = timezone(timedelta(hours=5, minutes=30))
DEPT = "General Medicine (Internal Medicine)"
ROLES = {
    "admin": "HOSPITAL_ADMIN",
    "sharma": "DOCTOR",
    "priya": "DOCTOR",
    "verma": "DOCTOR",
    "nurse": "NURSE",
    "pharmacy": "PHARMACIST",
    "lab": "LAB_TECHNICIAN",
    "desk": "FRONT_DESK",
    "billing": "BILLING_CLERK",
}
AP = "/appointments"
IP = "/ipd"
RX = "/clinical/prescriptions"


class CheckError(Exception):
    pass


def expect(value, reason):
    if not value:
        raise CheckError(reason)


async def api(client, path, data=None, method=None, pdf=False, headers=None):
    path = path.removeprefix("/api/v1")
    resp = await client.request(
        method or ("GET" if data is None else "POST"), "/api/v1" + path, json=data, headers=headers
    )
    route = re.sub(r"[0-9a-f-]{32,}", "{id}", path.split("?")[0])
    expect(resp.status_code in (200, 201), f"{route} HTTP {resp.status_code}")
    if pdf:
        expect(
            resp.headers.get("content-type", "").startswith("application/pdf")
            and resp.content.startswith(b"%PDF-"),
            "invalid PDF",
        )
        return None
    return resp.json()


class Demo:
    def __init__(self, args):
        self.args = args
        self.clients: dict[str, httpx.AsyncClient] = {}
        self.profiles: dict[str, dict] = {}
        self.rows: list[tuple[str, str, int]] = []
        self.today = datetime.now(ZONE).date()
        self.tomorrow = self.today + timedelta(days=1)
        self.slug = os.getenv("HMS_DEMO_SLUG", "")

    def creds(self, key):
        email = os.getenv("HMS_" + key.upper() + "_EMAIL", f"{key}-{self.slug}@example.org")
        password = os.environ["HMS_" + key.upper() + "_PASSWORD"]
        if self.args.prepare or self.args.exercise:
            expect(
                re.fullmatch(r"demo-[0-9a-f]{10}", self.slug)
                and email == f"{key}-{self.slug}@example.org",
                "dedicated demo accounts required",
            )
        return {"email": email, "password": password}

    def client(self):
        return httpx.AsyncClient(
            base_url=PILOT, headers={"Origin": PILOT}, timeout=25, trust_env=False
        )

    @asynccontextmanager
    async def check(self, label):
        start = perf_counter()
        try:
            yield
        except Exception as exc:
            self.rows.append((label, "FAIL", round(1000 * (perf_counter() - start))))
            print(str(exc) if isinstance(exc, CheckError) else type(exc).__name__, flush=True)
            raise
        else:
            self.rows.append((label, "PASS", round(1000 * (perf_counter() - start))))

    async def login(self, key):
        role = ROLES[key]
        portal = "hospital-admin" if key == "admin" else "doctor" if role == "DOCTOR" else "staff"
        c = self.client()
        self.clients[key] = c
        credentials = self.creds(key)
        await api(c, "/auth/login", {**credentials, "portal": portal})
        c.headers["X-CSRF-Token"] = c.cookies["csrf_token"]
        me = await api(c, "/auth/me")
        expect(
            me["role"] == role and me["email"] == credentials["email"] and me["is_active"],
            "role mismatch",
        )
        self.profiles[key] = me
        await api(
            c,
            "/appointments/settings"
            if key == "admin"
            else "/clinical/triage"
            if role in {"NURSE", "DOCTOR"}
            else "/pharmacy/drugs/search?q=para"
            if key == "pharmacy"
            else "/billing/bills"
            if key == "billing"
            else "/patients/",
        )
        return c

    async def logout(self, c):
        try:
            if "X-CSRF-Token" in c.headers:
                cookies = dict(c.cookies)
                await api(c, "/auth/logout", {}, "POST")
                c.cookies.clear()
                c.cookies.update(cookies)
                expect((await c.get("/api/v1/auth/me")).status_code == 401, "session still valid")
        finally:
            await c.aclose()

    async def prepare(self):
        async with self.client() as c:
            acc = self.creds("admin")
            await api(
                c,
                "/tenants/register",
                {
                    "hospital_name": "Synthetic Demo Hospital",
                    "slug": self.slug,
                    "admin_name": "Synthetic Administrator",
                    "admin_email": acc["email"],
                    "admin_password": acc["password"],
                    "has_inhouse_pharmacy": True,
                },
            )
        a = await self.login("admin")
        await api(
            a,
            "/wards/setup",
            {
                "mode": "INPATIENT",
                "wards": [
                    {"name": "General East", "ward_type": "GENERAL", "floor": 1, "total_beds": 6},
                    {"name": "ICU East", "ward_type": "ICU", "floor": 2, "total_beds": 4},
                ],
            },
        )
        for b in await api(a, IP + "/beds"):
            await api(
                a,
                IP + "/beds/" + b["id"] + "/tariff",
                {"bed_daily": 1500 if b["floor"] == 2 else 500, "nursing_daily": 100},
                "PUT",
            )
        settings = await api(a, AP + "/settings")
        dept = next(d["id"] for d in settings["departments"] if d["name"] == DEPT)
        await api(
            a,
            AP + "/departments/" + dept,
            {"is_active": True, "is_appointment_applicable": True},
            "PUT",
        )
        for code, cat, amount in [
            ("RADIOLOGY:XRAY", "RADIOLOGY", 90),
            ("OPD:CONSULTATION", "OPD_CONSULT", 500),
        ]:
            fee = await api(
                a,
                "/billing/tariffs",
                {
                    "service_code": code,
                    "service_name": "Synthetic " + cat,
                    "category": cat,
                    "unit_price": amount,
                    "gst_percentage": 0,
                },
                "PUT",
            )
        for n, (key, role) in enumerate(ROLES.items()):
            if not n:
                continue
            if n == 6:
                await asyncio.sleep(61)  # respect the staff registration rate limit
            person = await api(
                a,
                "/auth/register",
                {
                    **self.creds(key),
                    "full_name": "Synthetic " + key.title(),
                    "role": role,
                    "department": DEPT,
                },
            )
            if role == "DOCTOR":
                base = AP + "/doctors/" + person["id"]
                await api(
                    a,
                    base + "/eligibility",
                    {"is_appointment_applicable": True, "tariff_id": fee["id"]},
                    "PUT",
                )
                for day in (self.today, self.tomorrow):
                    await api(
                        a,
                        base + "/schedules",
                        {
                            "day_of_week": day.weekday(),
                            "start_time": "08:00",
                            "end_time": "23:45",
                            "slot_duration_minutes": 15,
                            "max_patients_per_slot": 1,
                        },
                    )
        await self.seed(a)

    async def seed(self, a):
        d = await self.login("sharma")
        catalog: list[dict] = []
        for term in (
            "paracetamol",
            "amoxicillin",
            "cetirizine",
            "ibuprofen",
            "metformin",
            "pantoprazole",
            "azithromycin",
            "amlodipine",
            "omeprazole",
            "salbutamol",
        ):
            for item in await api(d, "/pharmacy/drugs/search?q=" + term + "&limit=10"):
                if item.get("snomed_ct_code") and item["id"] not in {x["id"] for x in catalog}:
                    catalog.append(item)
                    if len(catalog) % 3 == 0:
                        break
            if len(catalog) >= 25:
                break
        expect(len(catalog) >= 25, "catalog smaller than expected")
        for i, item in enumerate(catalog[:25]):
            await api(
                a,
                "/pharmacy/inventory/batch",
                {
                    "drug_id": item["id"],
                    "batch_number": f"DEMO-{i}",
                    "expiry_date": str(self.today + timedelta(days=365)),
                    "quantity_in_stock": 80,
                    "unit_price": 12,
                    "mrp": 15,
                    "gst_percentage": 0,
                },
            )
        for surname in ("Walkin", "Appointment", "Ward"):
            await self.patient(a, surname)

    async def patient(self, a, surname):
        info = {
            "first_name": "Synthetic",
            "last_name": surname,
            "gender": "FEMALE",
            "phone": "90000" + str(uuid4().int % 100000).zfill(5),
            "date_of_birth": "1990-01-01",
            "age": self.today.year - 1990,
            "age_unit": "YEARS",
            "state": "Maharashtra",
            "district": "Mumbai",
            "address_line1": "Synthetic address",
            "privacy_consent": True,
        }
        p = await api(a, "/patients/", info)
        expect(
            p["uhid"].startswith("UHID-") and p["date_of_birth"] == "1990-01-01", "identity or DOB"
        )
        result = await api(a, "/patients/search", {"query": p["uhid"]})
        expect(result["total"] == 1 and result["items"][0]["id"] == p["id"], "UHID lookup")
        return p["id"]

    async def run(self):
        for key in ROLES:
            async with self.check("Login, me, role endpoint / " + key):
                await self.login(key)
        a, d, n, p = [self.clients[key] for key in ("admin", "sharma", "nurse", "pharmacy")]
        doc = self.profiles["sharma"]["id"]
        async with self.check("Roster, tariff, tomorrow slots x3"):
            doctors = await api(a, AP + "/eligible-doctors")
            config = await api(a, AP + "/settings")
            for key in ("sharma", "priya", "verma"):
                uid = self.profiles[key]["id"]
                item = next(r for r in doctors if r["id"] == uid)
                dep = next(r for r in config["departments"] if r["id"] == item["department_id"])
                staff = next(r for r in config["doctors"] if r["id"] == uid)
                expect(
                    dep["is_active"]
                    and dep["is_appointment_applicable"]
                    and staff["is_appointment_applicable"]
                    and staff["tariff_id"],
                    "eligibility",
                )
                slots = await api(a, f"{AP}/doctors/{uid}/slots?date={self.tomorrow}")
                expect(
                    any(
                        s["status"] == "AVAILABLE" and s["remaining_capacity"]
                        for s in slots["slots"]
                    ),
                    "slots",
                )
        async with self.check("Demo registry and ward map"):
            expect((await api(a, "/patients/"))["total"] >= 3, "patients missing")
            beds = await api(a, IP + "/beds")
            expect(beds, "no beds")
        async with self.check("CDCI autocomplete under 300 ms"):
            results = await api(d, "/pharmacy/drugs/search?q=paracetamol")
            drug = next(
                x
                for x in results
                if x["stock_status"] in ("IN_STOCK", "LOW_STOCK") and x.get("snomed_ct_code")
            )
        slow = self.rows[-1][2] >= 300
        if slow:
            self.rows[-1] = (self.rows[-1][0], "FAIL", self.rows[-1][2])
        async with self.check("Repeat CDCI under 300 ms"):
            again = await api(d, "/pharmacy/drugs/search?q=paracetamol")
            expect(again[0]["id"] == drug["id"], "stock ranking")
        if self.rows[-1][2] >= 300:
            self.rows[-1] = (self.rows[-1][0], "FAIL", self.rows[-1][2])
        if not self.args.exercise:
            return
        async with self.check("New synthetic patient, DOB/age, UHID"):
            pid = await self.patient(
                a, "Demo" + "".join(chr(65 + b % 26) for b in uuid4().bytes[:6])
            )
        async with self.check("Book today, check in and queue once"):
            day = await api(a, f"{AP}/doctors/{doc}/slots?date={self.today}")
            slot = next(x for x in day["slots"] if x["status"] == "AVAILABLE")
            dep_id = next(x["department_id"] for x in doctors if x["id"] == doc)
            booked = await api(
                a,
                AP + "/",
                {
                    "patient_id": pid,
                    "request_id": str(uuid4()),
                    "doctor_id": doc,
                    "department_id": dep_id,
                    "slot_start": slot["start_time"],
                },
            )
            check = await api(a, AP + "/" + booked["id"] + "/check-in", {})
            eid = check["encounter_id"]
            queue = await api(a, "/encounters/queue/" + quote(DEPT, safe=""))
            expect(
                check["token_number"]
                and sum(
                    row["patient_id"] == pid and row["token_number"] == check["token_number"]
                    for row in queue
                )
                == 1,
                "queue",
            )
        context = "/clinical/encounters/" + eid
        vitals = {"pulse": 72, "height": 170, "weight": 65}
        async with self.check("Nursing handover, start and resume data"):
            await api(
                n,
                context + "/handover",
                {
                    "patient_id": pid,
                    "doctor_id": doc,
                    "vitals": vitals,
                    "observation": "Synthetic test",
                },
            )
            start = await api(d, "/encounters/" + eid + "/start", {})
            expect(start["nursing_handover"]["vitals"]["pulse"] == 72, "handover")
            expect(
                any(
                    v["id"] == eid and v["handover_at"] and v["started_at"]
                    for v in await api(d, "/clinical/triage")
                ),
                "started badge",
            )
        medicine = {"drug_id": drug["id"], "drug_name": drug["name"]}
        rx = dict(
            **medicine,
            dosage="Synthetic",
            frequency="1-0-1",
            duration_days=3,
            quantity=6,
            meal_timing=["After Food"],
        )
        async with self.check("Allergy check, SOAP, lab, imaging and Rx"):
            review = await api(
                d, RX + "/check-allergies", {"encounter_id": eid, "items": [medicine]}
            )
            expect(not review["warnings"], "allergy review needed")
            test = await api(
                d,
                "/lab/tests",
                {
                    "name": "Synthetic test",
                    "price": 80,
                    "code": uuid4().hex[:12].upper(),
                    "category": "Synthetic",
                    "sample_type": "Synthetic",
                },
            )
            done = await api(
                d,
                context + "/complete",
                {
                    "request_id": str(uuid4()),
                    "subjective": "Synthetic complaint",
                    "objective": "Synthetic exam",
                    "assessment": "Synthetic assessment",
                    "plan": "Synthetic review",
                    "icd_codes": ["Z00.0"],
                    "vitals": vitals,
                    "prescription": [rx],
                    "labs": [{"test_id": test["id"]}],
                    "radiology": [{"modality": "XRAY", "body_part": "Synthetic"}],
                },
            )
            expect(
                done["note"]["digital_signature"]
                and done["prescriptions"][0]["status"] == "SIGNED"
                and done["lab_order_ids"]
                and done["radiology_order_ids"],
                "signed visit",
            )
        async with self.check("Signed PDF and auto-charge capture"):
            await api(d, done["prescription_pdf_urls"][0], pdf=True)
            bills = (await api(a, "/billing/bills?patient_id=" + pid))["items"]
            lines = [i["item_type"] for b in bills for i in b["items"]]
            expect(
                all(lines.count(x) == 1 for x in ["CONSULTATION", "LAB_TEST", "RADIOLOGY"]),
                "clinical charges",
            )
        async with self.check("Cash, UPI QR, invoice PDF and paid replay"):
            for b in bills:
                url = "/billing/bills/" + b["id"]
                due = Decimal(str(b["balance_due"]))
                expect(not b["has_unpriced_items"] and due > 0, "unpriced bill")
                # Never use a routable payment address or send a bank transaction.
                settings = "/billing/upi-settings"
                expect(not (await api(a, settings))["upi_vpa"], "expected blank demo UPI setting")
                try:
                    await api(a, settings, {"upi_vpa": "synthetic@demo.invalid"}, "PUT")
                    qr = await a.get("/api/v1" + url + "/upi-qr")
                    expect(qr.status_code == 200 and b"<svg" in qr.content, "QR")
                finally:
                    await api(a, settings, {"upi_vpa": None}, "PUT")
                for mode, amount in (("CASH", 1), ("UPI", due - 1)):
                    payment_headers = {"Idempotency-Key": str(uuid4())}
                    payload = {"payment_method": mode, "amount": str(amount)}
                    receipt = await api(a, url + "/payments", payload, headers=payment_headers)
                repeat = await api(a, url + "/payments", payload, headers=payment_headers)
                ledger = await api(a, url + "/ledger")
                expect(
                    ledger["bill"]["payment_status"] == "PAID"
                    and len(ledger["payments"]) == 2
                    and repeat["receipt_number"] == receipt["receipt_number"],
                    "paid replay",
                )
                await api(a, url + "/pdf", pdf=True)
        await self.inpatient(a, d, n, p, beds, doc, rx)

    async def inpatient(self, a, d, n, p, beds, doc, rx):
        async with self.check("New IPD case and ICU transfer"):
            pid = await self.patient(
                a, "Ward" + "".join(chr(65 + b % 26) for b in uuid4().bytes[:6])
            )
            visit = await api(
                a,
                "/encounters/",
                {"patient_id": pid, "doctor_id": doc, "encounter_type": "OPD", "department": DEPT},
            )
            source, target = (
                next(b for b in beds if b["status"] == "AVAILABLE" and b["floor"] == i)
                for i in (1, 2)
            )
            adm = await api(
                a, IP + "/admissions", {"encounter_id": visit["id"], "bed_id": source["id"]}
            )
            case = IP + "/admissions/" + adm["admission_id"]
            await api(
                d, case + "/transfers", {"bed_id": target["id"], "reason": "Synthetic transfer"}
            )
            current = {x["id"]: x for x in await api(a, IP + "/beds")}
            expect(
                current[source["id"]]["status"] == "HOUSEKEEPING"
                and current[target["id"]]["status"] == "OCCUPIED",
                "transfer",
            )
        async with self.check("TPA utilization and 80% alert"):
            await api(a, case + "/payer-splits", {"shares": {"INSURANCE_TPA": 10000}}, "PUT")
            await api(
                a,
                case + "/preauth",
                {
                    "insurer_name": "Synthetic",
                    "policy_number": "Synthetic",
                    "status": "APPROVED",
                    "approved_amount": 1000,
                },
                "PUT",
            )
            await api(a, IP + "/charge-tariffs", {"code": "SUPPLY:DEMO", "price": 850}, "PUT")
            await api(
                n, case + "/supplies", {"code": "DEMO", "event_id": str(uuid4()), "quantity": 1}
            )
            expect(
                any(
                    x["threshold"] == 80 and str(x["admission_id"]) == adm["admission_id"]
                    for x in await api(a, IP + "/billing-alerts")
                ),
                "missing threshold",
            )
        async with self.check("Pharmacy dispensing, eMAR and IPD ledger"):
            draft = await api(d, RX, {"encounter_id": visit["id"], "items": [rx]})
            signed = await api(d, RX + "/" + draft["id"] + "/sign", {}, "PUT")
            item = signed["items"][0]["id"]
            batch = await api(
                p,
                "/pharmacy/inventory/batch",
                {
                    "drug_id": rx["drug_id"],
                    "batch_number": "QA-" + uuid4().hex[:10],
                    "expiry_date": str(self.today + timedelta(days=180)),
                    "quantity_in_stock": 10,
                    "unit_price": 10,
                    "mrp": 12,
                    "gst_percentage": 0,
                },
            )
            await api(
                p,
                "/pharmacy/dispense?patient_id=" + pid,
                {
                    "dispensing_id": str(uuid4()),
                    "drug_inventory_id": batch["id"],
                    "prescription_item_id": item,
                    "quantity": 1,
                },
            )
            dose = await api(
                d,
                case + "/emar",
                {
                    "prescription_item_id": item,
                    "administration_type": "STAT",
                    "scheduled_time": datetime.now(ZONE).isoformat(),
                },
            )
            await api(n, IP + "/emar/" + dose["id"] + "/administrations", {"status": "GIVEN"})
            bill = await api(a, case + "/bill")
            expect(
                sum(i["ipd_charge_code"] == "MEDICINE" for i in bill["items"]) == 1
                and any(i["ipd_charge_code"] == "BED_CHARGE" for i in bill["items"]),
                "IPD autocharges",
            )
        async with self.check("Specialty summary and discharge"):
            template = await api(
                d,
                IP + "/discharge-templates",
                {"specialty": "Synthetic General", "sections": ["Overview"]},
                "PUT",
            )
            await api(a, case + "/settlement", {})
            for payer in (await api(a, case + "/bill"))["payers"]:
                if Decimal(str(payer["balance_due"])) > 0:
                    await api(
                        a,
                        case + "/payments",
                        {
                            "payment_id": str(uuid4()),
                            "payer": payer["payer"],
                            "payment_method": "NEFT",
                            "amount": str(payer["balance_due"]),
                        },
                    )
            await api(
                d,
                case + "/discharge",
                {
                    "template_id": template["id"],
                    "discharge_type": "NORMAL",
                    "sections": {"Overview": "Synthetic discharge"},
                },
            )
            expect(
                (await api(d, case + "/discharge"))["summary_payload"]["sections"]["Overview"]
                == "Synthetic discharge",
                "discharge",
            )
            for b in (source, target):
                for state in ("CLEANING", "COMPLETE"):
                    await api(n, IP + "/beds/" + b["id"] + "/status", {"status": state}, "PUT")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--prepare", action="store_true")
    opts.add_argument("--exercise", action="store_true")
    args = parser.parse_args()
    if args.base_url.rstrip("/") != PILOT:
        parser.error("Only the pinned OCI Pilot origin is supported")
    demo = Demo(args)
    completed = False
    try:
        async with demo.client() as c:
            async with demo.check("Pilot frontend"):
                r = await c.get("/")
                expect(r.status_code == 200 and 'id="root"' in r.text, "frontend")
            async with demo.check("DB / tables / MOCK / disabled"):
                h = (await c.get("/health")).json()
                expect(
                    h["database"] == "connected"
                    and h["status"] == "healthy"
                    and h["tables_initialized"]
                    and h["abdm_env"] == "MOCK"
                    and not (await api(c, "/abdm/status"))["integration_enabled"],
                    "health",
                )
            if not args.prepare:
                async with demo.check("Redis"):
                    expect(h.get("redis") == "connected", "Redis unavailable")
        if args.prepare:
            async with demo.check("Dedicated demo hospital, roster, slots and stock"):
                await demo.prepare()
        else:
            await demo.run()
        completed = True
    except Exception as exc:  # noqa: BLE001 - redact all exception text at the CLI boundary
        if not any(status == "FAIL" for _, status, _ in demo.rows):
            demo.rows.append((type(exc).__name__, "FAIL", 0))
    finally:
        for key, c in demo.clients.items():
            try:
                async with demo.check("Logout + revoked / " + key):
                    await demo.logout(c)
            except Exception as exc:  # noqa: BLE001 - always revoke remaining sessions
                print("Logout error:", type(exc).__name__)
    print("Check                                          Result     ms")
    for name, result, ms in demo.rows:
        print(f"{name:<49}{result:<7}{ms:6}")
    return int(not completed or not demo.rows or any(row[1] != "PASS" for row in demo.rows))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
