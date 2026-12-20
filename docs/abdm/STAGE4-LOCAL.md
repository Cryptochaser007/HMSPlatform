# Stage 4 · M1 identity and registration

**15 December 2026 IST · Local review only.** The working tree is based on `5794a2d` and includes the earlier local stages. The [original M1 audit](M1-READINESS.md) describes the older committed source. Keep ABDM disabled for the MVP. The private HMIS provider track remains an assumption for formal case selection.

## What staff can review

| Journey | Local behavior and evidence |
| --- | --- |
| Hospital registration | Staff can register without an ABHA and retain the hospital UHID. General patient creation, edits and appointment registration cannot assign a caller-supplied identity. A current, matching counter share can supply identifiers on creation, with a separate privacy consent. |
| Verify an existing UHID | Choose Aadhaar OTP in the portal, enter the existing UHID and confirm consent. The server checks an active account, retrieves the issuer profile with the user token and compares it with the OTP result. The portal offers a separate link confirmation when evidence is complete. Mobile and enrolment previews cannot authorize linking. |
| Confirm a link | The staff member needs ABDM_LINK. The encrypted, five-minute proof is scoped to hospital, mode, user and session, tied to the selected patient, and consumed once. The server checks name, complete non-estimated date of birth, gender, number, address and existing mappings. A successful link adds an audit event and preserves the UHID. Conflicting mappings require manual review. |
| Counter share | The canonical route accepts a validated share with HTTP 200. The older hyphenated route retains HTTP 202. The hospital and mode must match. A number is optional. A share can autofill a new registration once and stays unverified until independent verification. The form asks before replacing an existing draft, clears stale data and resets consent. |
| Retry and expiry | A correctable OTP refusal leaves the transaction available within its original lifetime. Reused or expired evidence fails. The counter commits the token before the background acknowledgement. A repeated delivery retries a failed reply with the same token. The expiry is calculated from the existing record. |
| Simulation | The portal labels simulated responses, removes invented patient and DOB defaults, and prevents simulated links and counter writes. Old shares without source evidence cannot autofill registrations. Printed page content and placeholder graphics are no longer presented as issued credentials. |

## Local evidence

The offline runner used disposable PostgreSQL 17 and Redis 7, isolated environment variables and synthetic records. It exercised cookie authentication and the mounted FastAPI routes with the restricted database role. The new tests stub outbound requests, gateway signing keys and selected encryption calls. A separate test exercises real RSA encryption with a temporary key. The older mandatory-case smoke tests override staff login. No NHA workbook case has been awarded.

| Check | Result |
| --- | --- |
| Full backend | 145 passed, zero skipped in 108.44 seconds |
| Focused rerun after the final type annotations | 68 passed, zero skipped in 13.18 seconds, including 12 Stage 4 cases. This is a subset of the full suite. |
| Migration rehearsal | Applied through 014, replayed 010–014, checked restricted-role access, unchanged encrypted canary and pre-010 restore. No hosted database was used. |
| Frontend | 17 tests passed, zero skipped. Includes both registration forms, stale-field removal, consent reset and simulated evidence checks. TypeScript and the Vite build passed using a temporary output directory. |
| Static checks | Ruff passed. Mypy found no issues in 134 files and reported two advisory notes for pre-existing untyped test functions. |

Use the [Stage 3 offline commands](STAGE3-LOCAL.md#reproduce-locally) for full and focused runs. Frontend coverage includes rendered components and handlers. No interactive browser or hosted session was tested.

## Files for review

- [Identity evidence](../../backend/app/abdm/m1_identity.py), [ABHA service](../../backend/app/abdm/abha_service.py), [staff routes](../../backend/app/api/v1/abdm.py), [callback routes](../../backend/app/abdm/callbacks.py) and [endpoint paths](../../backend/app/abdm/config.py).
- [Patient API](../../backend/app/api/v1/patients.py), [registration and counter checks](../../backend/app/services/patient_registration_share.py), [patient](../../backend/app/models/patient.py) and [share models](../../backend/app/models/abdm.py), [migration 014](../../backend/migrations/014_m1_patient_identity.sql).
- [Portal](../../frontend/src/pages/AbhaPortal.tsx), [profile presentation](../../frontend/src/components/patients/abhaEvidence.ts), [patient form](../../frontend/src/components/patients/PatientRegistration.tsx), [appointment form](../../frontend/src/components/appointments/BookingPatient.tsx), [API client](../../frontend/src/services/api.ts) and [types](../../frontend/src/types/index.ts).
- [Stage 4 tests](../../backend/tests/test_stage4_m1.py), [counter route coverage](../../backend/tests/test_stage3_gateway.py), [registration tests](../../backend/tests/test_patients.py), [M1 smoke tests](../../backend/tests/test_m1_mandatory.py), [frontend tests](../../frontend/tests/mvp-access.test.cjs) and [runner](../../scripts/run_mvp_regression.py).

## Boundaries before live use

1. **Database rollout.** Migration 014 replaces the base schema's global ABHA number constraint with normalized per-hospital uniqueness for number and address. Counter request IDs become hospital and mode scoped. Preflight existing index names and normalized collisions, including soft-deleted rows. The migration aborts on duplicates and never merges patient records. It does not reverify historical mappings. Review those before exchange.
2. **Provider flows.** Confirm exact issuer fields, account selection and token exchange for multi-account mobile recovery. Address activation, official card and QR retrieval, and unauthorised demographic enrolment remain unavailable in live modes. Enrolment suggestions are previews. No direct number/address OTP flow or complete end-to-end credential issuance is claimed. Validate on the [NHA M1 track](https://docs.abdm.gov.in/docs/hiecm/v3/milestones/m1) when authorized.
3. **Counter delivery.** The [NHA Scan and Register guide](https://docs.abdm.gov.in/docs/hiecm/v3/use-cases/scan-and-register) separates immediate receipt and delivery of the token within 30 seconds. The local path validates and persists the share before responding, then sends the reply. Automatic recovery without a redelivery, failure replies, independent worker recovery, time budgets and receipt in a PHR app still need verification. A year-only birth date cannot authorize automatic matching or a new identity attachment here. Staff can continue with ordinary registration.
4. **Gateway.** [Stage 3 trust inputs](STAGE3-LOCAL.md) are still required. The NHA Docs MCP was unavailable. Public documentation and the installed NHA 0.11.1 snapshot guided the local implementation. Sandbox credentials alone cannot resolve the remaining integration work.

No commit, push, hosted migration, deployment, environment change or Sandbox request was made. Stop here for owner review.
