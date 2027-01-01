"""Run the working-tree HMS suite on disposable local Docker services only."""
from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
BASE = (
    "scripts/supabase_schema.sql",
    "migrations/002_abdm_v3_exit_compliance.sql",
    "backend/migrations/003_stage1_multitenancy_and_rls.sql",
)
# Several historical migrations share numbers. Use the tested order explicitly.
CLINICAL = (
    "004_ward_setup", "005_staff_directory", "006_retire_demo_access",
    "004_ipd_center_module", "005_billing_tariffs_and_ledger",
    "006_patient_registration_upgrade", "007_appointments_and_doctor_schedules",
    "008_cdci_drugs_and_emr_rx_templates", "009_pharmacy_mode_and_emr_rx_ux",
)
CANDIDATE = (
    "010_complete_emr_and_secure_billing", "011_abdm_hip_link_confirmation",
    "012_abdm_hip_callback_hospital_scope", "013_abdm_callback_receipts",
    "014_m1_patient_identity",
    "015_m2_link_sessions",
    "016_m3_hiu_exchange",
    "017_m4_registry_evidence", "018_membership_eligibility", "011_billing_sequence_and_analytics", "020_front_desk_cashier", "021_staff_archival", "022_ipd_advances", "023_advance_receipt", "024_advance_settlement", "025_document_letterhead", "026_patient_optional_mobile",
)
# Applies in pytest and Python subprocesses (including the sample importer).
NETWORK_GUARD = """
import sys
def restrict(event, args):
    if event in ('socket.connect', 'socket.sendto'):
        addr = args[1]
        if isinstance(addr, tuple) and addr[0] in ('127.0.0.1','::1'):
            return
        raise PermissionError('Offline regression requires loopback')
    if event in ('socket.getaddrinfo','socket.gethostbyname','socket.gethostbyaddr'):
        if args[0] not in ('localhost','127.0.0.1','::1',None):
            raise PermissionError('External DNS blocked in regression')
sys.addaudithook(restrict)
sys.hms_offline = True
"""


def docker(*args: str, data: str | None = None) -> str:
    proc = subprocess.run(["docker", *args], input=data, capture_output=True,
                          encoding="utf-8", timeout=90, check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr[-1500:])
    return proc.stdout.strip()


@contextmanager
def service(image: str, port: int, *options: str) -> Iterator[tuple[str, str]]:
    cid = docker("run", "--pull=never", "--rm", "-d", "-p", f"127.0.0.1::{port}",
                 *options, image)
    try:
        address = docker("port", cid, f"{port}/tcp")
        host, bound = address.rsplit(":", 1)
        if host != "127.0.0.1" or not bound.isdecimal():
            raise RuntimeError("Unexpected Docker binding")
        check = (("pg_isready", "-U", "postgres", "-h", "127.0.0.1") if port == 5432
                 else ("redis-cli", "ping"))
        for _ in range(60):
            try:
                docker("exec", cid, *check)
                break
            except RuntimeError:
                time.sleep(0.5)
        else:
            raise RuntimeError(f"{image} did not start")
        yield cid, bound
    finally:
        docker("rm", "-f", cid)


def rehearse(source: Path, cid: str, runtime_password: str, key: bytes) -> None:
    target = "baseline"

    def sql(query: str, db: str | None = None) -> str:
        return docker("exec", "-i", cid, "psql", "-XqAt", "-U", "postgres",
                      "-v", "ON_ERROR_STOP=1", "-d", db or target, data=query)

    def apply(path: str) -> None:
        print(f"Applying {path}", flush=True)
        sql((source / path).read_text(encoding="utf-8"))

    sql("CREATE DATABASE baseline; CREATE DATABASE hms_test; CREATE DATABASE hms_m2_link_test;"
        "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE service_role;", "postgres")
    for path in BASE:
        apply(path)
    # Mirror the restricted role documented in STAGE1_SUPABASE_SETUP.txt.
    sql(f"CREATE ROLE hms_runtime LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '{runtime_password}';")
    sql("""
        GRANT USAGE ON SCHEMA public TO hms_runtime;
        DO $$ DECLARE tab text; BEGIN
          FOREACH tab IN ARRAY ARRAY['hospitals','departments','users','patients','encounters',
            'clinical_notes','admissions','prescriptions','prescription_items','lab_tests',
            'lab_orders','lab_results','radiology_orders','radiology_reports','bills',
            'bill_items','payments','wards','beds','drugs','drug_inventory','dispensings',
            'quality_indicators','quality_measurements','incident_reports','consents',
            'abdm_share_profiles','abdm_care_context_links','abdm_consent_artefacts',
            'hfr_facilities','hpr_practitioners','referrals','insurance_policies','insurance_claims']
          LOOP
            IF to_regclass('public.'||tab) IS NOT NULL THEN
              EXECUTE format('GRANT SELECT,INSERT,UPDATE,DELETE ON public.%I TO hms_runtime',tab);
            END IF;
          END LOOP;
        END $$;
        GRANT SELECT,INSERT ON audit_logs,abdm_transaction_logs TO hms_runtime;
        GRANT EXECUTE ON FUNCTION hms_current_hospital_id() TO hms_runtime;
    """)
    for name in CLINICAL:
        apply(f"backend/migrations/{name}.sql")
    ciphertext = Fernet(key).encrypt(b"synthetic legacy patient").decode()
    sql(f"""INSERT INTO patients(hospital_id,registration_number,first_name,last_name,date_of_birth,gender,phone)
            SELECT id,'MVP-CANARY','{ciphertext}','Synthetic','1990-01-01','MALE','{ciphertext}'
            FROM hospitals WHERE code='default';""")
    probe = "SELECT first_name FROM patients WHERE registration_number='MVP-CANARY'"
    docker("exec", cid, "pg_dump", "-U", "postgres", "-Fc", "-f", "/tmp/before.dump", target)
    target = "hms_test"
    docker("exec", cid, "pg_restore", "--exit-on-error", "-U", "postgres",
           "-d", target, "/tmp/before.dump")
    for _ in range(2):
        for name in CANDIDATE:
            apply(f"backend/migrations/{name}.sql")
    if sql(probe) != ciphertext:
        raise RuntimeError("Encrypted migration canary changed")
    flags = sql("""
        SET ROLE hms_runtime;
        SELECT row_security_active('patients') AND NOT EXISTS (SELECT FROM patients)
        AND row_security_active('abdm_share_profiles')
        AND to_regclass('uq_m1_patient_number') IS NOT NULL
        AND to_regclass('uq_m1_patient_address') IS NOT NULL
        AND to_regclass('uq_m1_hospital_share') IS NOT NULL
        AND row_security_active('abdm_link_sessions') AND NOT EXISTS (SELECT FROM abdm_link_sessions)
        AND row_security_active('hfr_facilities') AND row_security_active('hpr_practitioners')
        AND row_security_active('abdm_registry_drafts') AND row_security_active('abdm_registry_links')
        AND NOT has_table_privilege('abdm_registry_links','DELETE')
        AND NOT has_table_privilege('hpr_practitioners','TRUNCATE')
        AND row_security_active('abdm_hiu_requests') AND row_security_active('abdm_hiu_grants')
        AND row_security_active('abdm_hiu_pages') AND NOT has_table_privilege('abdm_hiu_pages','DELETE')
        AND NOT has_table_privilege('abdm_hiu_grants','TRUNCATE')
        AND row_security_active('abdm_callback_receipts')
        AND has_table_privilege('abdm_callback_receipts','INSERT')
        AND NOT has_table_privilege('abdm_callback_receipts','UPDATE')
        AND NOT has_table_privilege('abdm_callback_receipts','DELETE')
        AND has_column_privilege('hospitals','upi_vpa','UPDATE')
        AND NOT has_table_privilege('audit_logs','UPDATE')
        AND NOT has_table_privilege('payments','DELETE')
        AND (SELECT count(*)=3 FROM pg_policies WHERE schemaname='public'
             AND policyname IN ('hip_link_callback_lookup','hip_callback_hospital_lookup','hiu_callback_hospital_lookup'));
    """)
    if flags != "t":
        raise RuntimeError("Unexpected runtime scope or grants")
    sql("CREATE DATABASE rollback_test", "postgres")
    docker("exec", cid, "pg_restore", "--exit-on-error", "-U", "postgres",
           "-d", "rollback_test", "/tmp/before.dump")
    if sql(probe, "rollback_test") != ciphertext or sql("""
        SELECT count(*) FROM information_schema.columns WHERE table_schema='public'
        AND (table_name,column_name) IN (('clinical_notes','finalized_at'),
        ('payments','idempotency_digest'),('hospitals','upi_vpa'),
        ('abdm_care_context_links','link_request_mode'),('abdm_callback_receipts','body_hash'),('abdm_share_profiles','source_mode'),
        ('abdm_link_sessions','evidence'),('abdm_hiu_pages','record_cipher'),('abdm_registry_drafts','encrypted_form'));
    """, "rollback_test") != "0":
        raise RuntimeError("Rollback rehearsal mismatch")
    print("Migration replay, restricted role and pre-010 restore passed.", flush=True)


def snapshot(path: Path) -> None:
    for pattern in ("backend/app/**/*.py", "backend/tests/**/*.py", "backend/migrations/*.sql",
                    BASE[0], BASE[1], "scripts/supabase_seed.sql", "scripts/import_cdci_drugs.py",
                    "scripts/seed_pilot_inventory.py", "scripts/data/cdci_sample.tsv", "pyproject.toml"):
        for source in ROOT.glob(pattern):
            target = path / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    (path / "sitecustomize.py").write_text(NETWORK_GUARD, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journey", action="store_true", help="Only run the two-hospital journey")
    parser.add_argument("--gateway", action="store_true", help="Only run the offline callback checks")
    parser.add_argument("--nrces-package", type=Path, help="Check against a local ndhm.in 6.5.0 package")
    parser.add_argument("--coverage-xml", type=Path, help="Write backend coverage XML after a successful full run")
    args = parser.parse_args()
    if args.coverage_xml and (args.gateway or args.journey):
        parser.error("Coverage requires a full run")
    host = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not host.startswith(("unix://", "npipe:////./pipe/")) or os.environ.get("DOCKER_HOST"):
        raise RuntimeError("Use a local Docker context without DOCKER_HOST")
    owner, user = secrets.token_hex(24), secrets.token_hex(24)
    key = Fernet.generate_key()
    with (
        tempfile.TemporaryDirectory(prefix="hms-local-") as tmp,
        service("postgres:17-alpine", 5432, "-e", f"POSTGRES_PASSWORD={owner}") as (cid, pg),
        service("redis:7-alpine", 6379) as (_, redis),
    ):
        snapshot(Path(tmp))
        rehearse(Path(tmp), cid, user, key)
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT", "COMSPEC", "LOCALAPPDATA",
        }}
        env.update(
            DATABASE_URL=f"postgresql+asyncpg://hms_runtime:{user}@127.0.0.1:{pg}/hms_test",
            STAGE1_OWNER_URL=f"postgresql://postgres:{owner}@127.0.0.1:{pg}/hms_test",
            REDIS_URL=f"redis://127.0.0.1:{redis}/0", HMS_M2_TEST_POSTGRES_PORT=pg,
            HMS_M2_TEST_OWNER_PASSWORD=owner, SECRET_KEY=secrets.token_hex(32),
            ENCRYPTION_KEY=key.decode(), ABDM_ENABLED="false", ABDM_ENV="MOCK", HMS_LOCAL_REGRESSION="1",
            PYTHONPATH=os.pathsep.join([tmp, str(Path(tmp) / "backend")]),
            PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        )
        if args.nrces_package:
            package = Path(tmp) / "nrces.tgz"
            shutil.copyfile(args.nrces_package, package)
            if hashlib.sha256(package.read_bytes()).hexdigest() != "41fa99955adbd1983a235d7c7136b30f423ce34ff541d86b354d95b7704527d4":
                raise RuntimeError("Unexpected NRCeS profile package")
            env["HMS_NRCE_PROFILE_PACKAGE"] = str(package)
            print("Using pinned NRCeS 6.5.0 offline snapshot checks", flush=True)
        report = Path(tmp) / "results.xml"
        targets = ["backend/tests/test_mvp_regression.py"] if args.journey else ["backend/tests"]
        if args.gateway:
            targets = [f"backend/tests/test_{name}.py" for name in (
                "stage7_m4", "stage6_m3", "stage5_m2", "stage4_m1", "stage3_gateway", "abdm_gateway_routing", "abdm_prescription_export",
                "hip_callback_preflight", "m2_link_confirmation", "m1_mandatory",
            )]
        coverage_args = []
        if args.coverage_xml:
            # Plugin auto-loading stays disabled in the isolated test process.
            coverage_args = ["-p", "pytest_cov.plugin", "--cov=backend/app",
                             "--cov-report=term", "--cov-report=xml:coverage.xml"]
        run = subprocess.run([
            sys.executable, "-c",
            "import sys; sys.hms_offline or sys.exit(2); import pytest; sys.exit(pytest.main(sys.argv[1:]))",
            "-p", "pytest_asyncio.plugin", "-p", "no:cacheprovider", "-q", "-ra", "--maxfail=4",
            "--tb=short", "--show-capture=no", "--junitxml=results.xml",
            *coverage_args, *targets,
        ], cwd=tmp, env=env, timeout=600, check=False)
        if run.returncode:
            return run.returncode
        cases = ET.parse(report).findall(".//testcase")
        if not cases or any(case.find("skipped") is not None for case in cases):
            raise RuntimeError("MVP baseline requires a nonempty run with zero skips")
        if args.coverage_xml:
            xml = Path(tmp) / "coverage.xml"
            if int(ET.parse(xml).getroot().get("lines-covered", "0")) <= 0:
                raise RuntimeError("Empty backend coverage report")
            shutil.copyfile(xml, args.coverage_xml)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
