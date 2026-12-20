# Stage 7 · Facility and professional registries

**Local review only · 15 December 2026 IST**. Working tree based on `5794a2d` including previous uncommitted stages. The [original M4 audit](M4-READINESS.md) describes the earlier code. The [case index](CASES.csv) is unchanged. No workbook case has been awarded a pass.

## What changes for the hospital

A failed lookup can no longer invent an active hospital or verified doctor. Ordinary hospital setup, the staff roster and clinical signing stay separate from registry approval. The [prescription PDF](../../backend/app/services/prescription_pdf.py) still uses the doctor's local registration number. It can include an HPR ID only with current matching registry evidence. The existing [client](../../frontend/src/services/api.ts) sends practitioner sync details in the request body. There is no new public registration screen or automatic submission.

## Local workflow

Staff endpoints are under `/api/v1/registry` in [registry.py](../../backend/app/api/v1/registry.py). They require the integration gate, a hospital session and the applicable administration or staff-management permission. The [binding](../../backend/app/abdm/m4_registry.py) checks the hospital, environment, facility, bridge and service assignments. Every adapter response must match the request, environment, hospital and bridge. Only tests supply an adapter. Ordinary installations refuse registry activity even if someone chooses a live mode.

| Operation | Evidence required and local result |
| --- | --- |
| POST `hfr/sync` | [Facility lookup](../../backend/app/abdm/hfr_service.py) requires one exact configured facility with explicit active and verified evidence. Empty, partial, ambiguous and simulated results never create a verified row. |
| POST `hpr/sync` | [Professional lookup](../../backend/app/abdm/hpr_service.py) matches registration, council and name to a single active hospital doctor. An inactive or suspended result blocks exchange. A failed refresh of a previously verified identity withdraws trust without replacing its profile with sample values. The read-only verification route never writes evidence. |
| POST `bridge` | HIP and HIU have separate readbacks. Changing a service requires explicit confirmation. An update acknowledgement alone cannot activate it. Wrong facility, bridge, service, name, state or missing confirmation keeps exchange blocked. |
| POST `applications`, GET or PUT `applications/{id}` | [Application workflow](../../backend/app/abdm/m4_onboarding.py) checks synthetic registry codes, clinical account identity or inpatient capacity. One open application per subject. The originating admin can review and correct the encrypted draft using its current version. |
| POST `applications/{id}/submit` | Requires confirmation, current local version, registry ownership and remote revision for updates. Professional submission also requires consent and fresh authenticated contact evidence matching the professional. Only the connector provides the transient professional token. Repeated submission after acknowledgement returns the stored receipt. |
| POST `applications/{id}/refresh` | Tracking ID, application, kind and target must agree. Approval and rejection retire the encrypted form. Approval never grants exchange rights. An independent positive sync is required. |

[Migration 017](../../backend/migrations/017_m4_registry_evidence.sql) creates missing registry tables and adds scoped bridge and application records. The four tables enforce hospital RLS. Runtime grants exclude deletion and truncation. Existing status strings alone do not establish trusted provenance. [Evidence checks](../../backend/app/abdm/m4_evidence.py) apply a **24-hour local freshness limit** to readbacks, a conservative project choice subject to review. A matching active facility, active service and verified clinical identity are required by the [HIP export](../../backend/app/abdm/hip_service.py) and [HIU requests and viewer](../../backend/app/abdm/hiu_service.py).

## Verification boundaries

[Registry tests](../../backend/tests/test_stage7_m4.py) use synthetic HTTP sessions against the mounted FastAPI routes with PostgreSQL RLS and a stub registry. Owner connections only prepare and inspect disposable fixtures. [M2](../../backend/tests/test_stage5_m2.py) and [M3](../../backend/tests/test_stage6_m3.py) use seeded synthetic evidence and the real authorization check. Two older isolated tests with fake database sessions explicitly mock the exchange check. The local runner disables non-loopback Python connections and excludes local environment files. No live gateway, patient or clinician identity, deployment or shared database was used.

## Results

- The first full run found two mismatches when an unset revision appeared in new drafts. The review endpoint now omits absent fields. The final [isolated regression](../../scripts/run_mvp_regression.py) with the pinned NRCeS 6.5.0 package passed 169 tests in 142.72 seconds, including five M4 tests. Zero skipped. A suspended HIP author and a disconnected HIU each blocked the corresponding outbound action.
- PostgreSQL 17 replayed migrations 010 through 017 twice. Restricted-role checks, encrypted canary and restoration of the synthetic pre-010 backup passed. A hosted upgrade from the optional legacy registry schema still needs separate rehearsal.
- Ruff passed. Mypy found no errors in 145 source files and reported two existing untyped-function notes. All 19 frontend regression tests passed, TypeScript passed and Vite built into a temporary directory. No interactive browser test was run.

## Before live use

- Reconcile the [NHA M4 reference](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4) and [bridge update contract](https://docs.abdm.gov.in/docs/hiecm/v3/api/m4/endpoints/m4-multiple-hrp-api/01-m4-post-v1-bridges-mutiplehrpaddupdateservices) with authorized test vectors. Local operation names and response envelopes are internal stub contracts. Live transport, trust credentials, portal evidence and lost-response reconciliation still require independent verification.
- The rehearsal starts with a bound hospital and synthetic professional ID. First-time identity issuance, OTP and recovery, actual file upload and retention, complete registry forms and codes, and the interactive admin journey remain open. Confirm whether one clinician must be linked to several hospitals before changing the existing global HPR uniqueness constraint.
- Confirm the applicable workbook and provider type. The original snapshot contains 190 M4 rows, including one without a case ID. The tests exercise selected journeys only. Repeat against authorized fixtures and obtain separate approval before any hosted action.
