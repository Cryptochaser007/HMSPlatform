# Pilot evidence review · v1.0.0-demo

**Decision · synthetic demonstration only.** Hospital accreditation requires institutional evidence and assessment. The [NABH hospital standards, sixth edition](https://portal.nabh.co/images/Standards/NABH%20Hospital%20Accreditation%20Standard%206th%20Edition%20January%202025.pdf#page=177) provide the reference framework. The grouping below follows the requested review topics. It is not an official clause-by-clause assessment. At application freeze the hyphenated checklist was empty. See the addendum below for the complete review of the subsequently populated file.

| Review area | Observed evidence | Outstanding proof and owner |
| --- | --- | --- |
| IMS.3 / IMS.5 · Identity and access | Unique registration number in scripts/supabase_schema.sql. Role checks in backend/app/core/rbac.py and security.py. Doctor, nursing and hospital workspaces have distinct navigation. The matrix route is restricted to Super Admin. | Hospital IT must review individual access, onboarding, revocation and periodic recertification. Review patient merges and duplicate-person detection separately from unique UHIDs. |
| IMS.3 / IMS.5 · Audit | The core audit logger chains records and migration 003 blocks update and delete. Billing regression exercises chain evidence. WASA masking and tenant-scoped queries are present. | Engineering must demonstrate one patient export across encounter, invoice and document IDs with actor, action and time. View, edit, download and physical print coverage is unproven. Do not represent a PDF download as a print. |
| IMS.4 · Clinical record | clinical_service.py records finalized times and a SHA-256 integrity digest, with a linked amendment path. Synthetic tests exercise signature, replay and prior-note preservation. | A digest alone does not establish a legally authenticated signature. Verify overwrite protection across privileged and legacy paths and evidence of author authentication. |
| IMS.4 · Discharge | ipd_service.py stores finalized_by, discharged_at, summary and billing clearance, then starts housekeeping. | Confirm signed summary issuance, retained versions, amendments, authorship and receipt by the patient. Full electronic signature evidence is outstanding. |
| IMS.1 / IMS.5 · Recovery | Two pre-change PG17 custom dumps, integrity and isolated restore rehearsal. See below. | Operations should schedule nightly encrypted off-host copies and monthly isolated restore drills with retention and alerts. No recurring schedule or off-site copy verified here. Validate key recovery, storage objects, RTO and RPO. |
| MOM | Catalogue, scoped stock, prescription allergy checks, eMAR and dispensing controls have synthetic tests. | Pharmacy lead must review formulary approvals, look-alike and sound-alike alerts, interaction rules, overrides and adverse event process. Substring allergy matching is insufficient by itself. |
| PSQ | OPD waiting time and target flags are implemented. Quality indicators, measurements, incident root causes and corrective action APIs are in backend/app/api/v1/quality.py and services/quality_service.py. | Quality lead should validate independent OPD and lab turnaround denominators, live lab feeds, preventive actions, owner deadlines, effectiveness checks and closure reports. A complete quality workspace was not observed. |

## Recovery evidence

Archive directory on the operator workstation is `D:\HMSPlatform-Pilot-Backup\demo-archives\v1.0.0-demo-20261220T100000Z`. Timestamp comes from the backup host. The dump contains the Pilot application public schema and data, excluding managed auth/storage, secrets and external files. The archive is compressed and requires restricted, encrypted storage. A checksum does not encrypt it.

The restore ran without networking in a fresh postgres:17-alpine container. Install pg_trgm in public, pgcrypto and uuid-ossp in extensions. Pre-create non-login roles hms_system, anon, authenticated, service_role, hms_runtime and supabase_admin. Keep the empty public schema and omit only its CREATE statement using the restore list. Run from the archive directory against an empty test database only.

```sh
sha256sum -c SHA256SUMS && grep -v " SCHEMA - public " contents.txt >restore.list && pg_restore -L restore.list --exit-on-error --single-transaction --no-owner --dbname="${EMPTY_TEST_DSN:?}" hms.dump
```

| Check | Hospitals | Patients | Drugs | Bills | Audit rows |
| --- | ---: | ---: | ---: | ---: | ---: |
| Restored | 14 | 8 | 106467 | 8 | 395 |
| After migrations 011 through 017 | 14 | 8 | 106467 | 8 | 395 |
| After second migration pass | 14 | 8 | 106467 | 8 | 395 |
| Live count sampled after dump | 14 | 8 | 106467 | 8 | 396 |

The live count was collected separately. A one-row audit difference remains unexplained by this comparison. No exact point-in-time parity claim. Nine target tables passed enabled and forced RLS assertions. The local suite passed 188 cases, including synthetic and stubbed workflows. No production database restore was attempted.

## Final Pilot evidence and checklist addendum

The 679-line [architecture checklist](NABH-CHECKLIST.md) was populated after the application freeze. This review uses its version 1.0, SHA-256 `56458A1B1FF380E5C6DA21F56930DC0D490BF06C5BF86BD434DA512FE11DF084`, and application tag `v1.0.0-demo` at `68daeba`. It covers the requested source topics without adopting unverified objective-element numbers. **Pilot** means observed using synthetic accounts. **Local** means isolated tests or stubs. **Source** means an implementation path exists. **Gap** means evidence is absent or insufficient.

The final post-release archive is `D:\HMSPlatform-Pilot-Backup\demo-archives\v1.0.0-demo-20261220T142511Z\hms.dump`. Its SHA-256 is `64D278F30CE6BD2734A13D82629581356CB454A7B92DD2D480EB13EDA8C79163`. Both manifests passed and the Git bundle verified. A new isolated restore matched the sampled 14 hospitals, 10 patients, 106,467 catalogue rows, 10 invoices, 468 audit rows and 49 distinct stocked products across two hospital inventories. Each stock-enabled hospital had 25 distinct live products at migration verification. The old API started on loopback with the upgraded schema in six seconds. Full cutover time remains unmeasured.

### Sections 1, 2 and 12 · Module readiness and delivery phases

| Scope | Evidence | Remaining work |
| --- | --- | --- |
| 1–2 · Tenant, hospital and user administration | Pilot hospital, department, separate staff accounts, role guards, revocation and local isolation tests | Parent organisations, branch hierarchy, delegated administration and formal privilege reviews |
| 3 · Patient registration | Pilot creation, UHID and search. Local identity, consent, DOB and update checks | Formal duplicate-person resolution, merge and representative verification |
| 4–5 · Appointments, OPD, IPD and EMR | Pilot booking, token, nursing handover, SOAP, signed Rx, admission, transfer and discharge. Cancellation and reschedule covered locally and by earlier Pilot review | Cross-visit reconciliation, signed discharge evidence and emergency intake through treatment |
| 6 · Nursing, ICU and OT | Pilot assessment, vitals and eMAR. Source for OT scheduling and ICU telemetry in ipd_service.py | Nursing care plans, monitor/device validation, ICU flowsheets and perioperative sign-off |
| 7 · Pharmacy and CDSS | Pilot stock, coded catalogue, dispensing and allergy request. Doctor signs the prescription | Interaction, dose and LASA rules, reconciliation, adverse event closure, governance and clinical validation |
| 8 · Laboratory and radiology | Pilot generated orders and charges. Lab and imaging APIs exist | Specimen chain, verification, result delivery, reporting, turnaround and complete staff workstations |
| 9 · Billing and insurance | Pilot cash and synthetic UPI entries, QR rendering, payment replay, PDF, preauthorization and threshold alert. Refund and cancellation controls covered separately | Production payment reconciliation, insurer claims adjudication and payer-specific settlement |
| 10–13 · ABDM | Local M1–M4 evidence below | External validation pending |
| 14–15 · Entry-Level and Full Accreditation | Gap for both programmes | Licensed, versioned framework and operating evidence required separately |
| 16–17 · HRM, FMS, quality and reporting | Staff directory, operational dashboards, quality measurements and incidents | Credentialing, competency, facility maintenance, safety, enterprise compliance and validated analytics |
| 18 · Production validation | Pilot REST and UI checks. No live ABDM or Production change | Cold medicine search 955 ms exceeded 300 ms. Repeat 255 ms. Load, DR, integration and production approval open |

### Section 3 · Both accreditation programmes

**Entry-Level.** No versioned standards or objective-element master, applicability assessment, departmental allocation or progress record was demonstrated. An incident record cannot substitute for document evidence, an internal audit, finding, approved corrective action or readiness decision. Quality measurements support a limited dashboard only.

**Full Accreditation.** Validate the official licensed edition before assigning objective elements. The checklist codes below are working references.

| Group | Candidate evidence | Evidence still required |
| --- | --- | --- |
| AAC | UHID, appointment, admission and handover | Continuity, assessment completeness, referral and emergency pathway review |
| COP | Signed OPD notes and IPD documentation | Specialty plans, procedure checks and discharge sign-off |
| MOM | Medicines and eMAR | Pharmacist review, reconciliation, LASA, ADR and interaction governance |
| PRE | Registration privacy notice and consent records | Patient rights, education, language support and acknowledgement |
| HIC | Bed turnover states | Surveillance, infection control policy, audit and response |
| PSQ | Indicators and incident recording | Verified denominators, CAPA, effectiveness and review |
| ROM | Hospital administration | Governing body, committees and documented decisions |
| FMS | Ward inventory and maintenance state | Asset register, calibration, maintenance, drills and safety inspections |
| HRM | Staff roster and role permissions | Licence renewal, privileges, training and competency |
| IMS | Record identifiers, access guards, audit and recovery | Retention, export, access review and full recovery evidence |

**Engine.** No evidence of a linked requirement master with versions, chapter/standard/objective hierarchy, hospital enrolment, applicability, department owner, status, evidence attachments, approvals, review or expiry. Internal audits, non-conformities, preventive actions, effectiveness checks and management review remain gaps. Quality indicators, incident RCA and corrective action fields are partial evidence only. None of the nine proposed states from Not Started through Corrective Action Required constitutes an implemented accreditation decision. Keep all nine in a future governed workflow with applicability reasons and evidence-based approvals.

### Sections 4–5 · Integration and traceability

Review the [case inventory](abdm/CASES.csv), [callback contracts](abdm/CALLBACK-CONTRACTS.md) and stage 4–7 tests. The four provider groups are independently tested with stubs. External traffic remains behind the ABDM client and feature gate. Do not enable live calls on the basis of the following evidence.

| Journey and requested mapping | Existing evidence and acceptance check | Gaps |
| --- | --- | --- |
| Registration and identification · AAC/IMS, M1 | test_stage4_m1.py checks scoped verification, identity binding, share counter, rejection, expiry and replay. OTP, profile, search, address and link handlers exist | Approved creation/verification variants, supported unlink, duplicate-person handling and end-to-end UHID/profile sync |
| OPD, prescriptions, lab and discharge · AAC/COP/MOM/IMS, M2 | test_stage5_m2.py and HIP route tests cover discovery/link challenges, consent, token reuse, callbacks, retries, revocation, encryption and generated documents | Real gateway and consent signature trust, notifications and separate pharmacy, lab and IPD sharing proof |
| External history · AAC/COP, M3 | test_stage6_m3.py covers consent requests, grant, denial, expiry, revocation, decryption, pages, provenance/scope and viewer projections | Live retrieval, patient-history reconciliation, complete provenance display and governed CDSS use |
| Consent management · PRE/IMS, M2–M3 | Test invalid, expired and cross-hospital grants and reject replayed or mismatched records | External artefact and audit evidence across both directions |
| Doctor credentials and hospital registration · HRM/ROM/FMS, M4 | test_stage7_m4.py covers HPR/HFR application review, bridge activation, ID reconciliation and stale/suspended records | Live lookup and verification, professional association, facility onboarding and status sync |
| Audit logs and security · IMS/PSQ, all | Tenant isolation tests, gateway authentication tests and audit-chain checks | Map every event to a licensed objective, evidence owner, acceptance case and review date |

The table links journeys to internal evidence. A durable cross-reference from module and feature through framework, chapter, standard, objective, milestone, evidence source and acceptance test is still missing.

### Sections 6–8 · Architecture and data inventory

React, Vite, TypeScript, FastAPI, PostgreSQL, role permissions and hospital RLS are present. The modular monolith separates core, API, models, schemas and services. The proposed modules tree is conceptual. Clinical logic uses ABDM services and FHIR helpers. A complete direct-call boundary audit, independent report/worker layer, durable async queue, encrypted object-store restore and least-privilege review remain open. Container definitions exist. Pilot runs systemd and Nginx.

| Proposed domain | Source equivalents and missing structures |
| --- | --- |
| Platform | hospitals, departments, users, staff_directory and RBAC code. Separate tenant settings, locations and relational role/permission assignments are unproven. Hospital ID is the boundary. |
| Clinical | patients contains identifiers and contact details. appointments, encounters, admissions, ipd_bed_stays, clinical_notes, consents, OT and ICU data exist. Separate contact/representative, diagnosis, observations, care-plan, procedure and general document registries are incomplete. |
| Medication | drugs combines brand, substance and form. prescription_items, prescriptions, dispensings, drug_inventory and eMAR cover orders and administration. Standalone rules, reconciliation and ADR data remain gaps. |
| NABH | quality_indicators, quality_measurements and incident_reports exist. All framework, version, applicability, enrolment, assessment, compliance, evidence-link/review, internal-audit, findings and CAPA entities require implementation or evidence. |
| ABDM | Hospital settings, patient identity fields, callback receipts, transaction logs, consent artefacts, context links, sessions, HIU requests/grants/pages, HFR/HPR, registry links and drafts exist. Validate bridge, auth-session, HIP request and record metadata lifecycle against current official contracts. |
| Governance and facility | Staff records exist. Policies, versions, committees, memberships, minutes, meeting actions, privileges, qualifications, training, competency, assets, maintenance, calibration and drill records remain gaps. |
| Controls | audit_logs, Redis sessions, payment keys and replay checks exist. Separate security event store, outbox, integration jobs, notification history, governed file metadata and legal holds are unverified. |

UUIDs, FKs, tenant-aware uniqueness, encryption, amendment history, sensitive mutation logging and forced RLS have selected evidence. A comprehensive column-level inventory and proof for all tables remain open. Alembic scaffolding exists. The tested release order is explicit SQL in scripts/run_mvp_regression.py.

### Sections 9–11 · Contracts, FHIR and operational controls

- Patient and encounter create/read are under /api/v1. A merge endpoint was not established. Admission and discharge use /ipd/admissions and its case routes. The five proposed NABH framework, enrolment, requirement, compliance and evidence routes are gaps.
- Internal ABDM routes differ from the proposed milestone aliases. Existing surfaces include ABHA OTP, verification and linking, HIP callback discovery/link and information requests, HIU consent requests/list/fetch and registry HFR/HPR sync and bridge operations. Do not document proposed paths as supported external contracts.
- backend/app/utils/fhir.py has builders for Patient, Practitioner, Organization, Encounter, Condition, MedicationRequest, Observation, DiagnosticReport and Composition including discharge and clinical documents. MedicationDispense, Procedure and AllergyIntolerance mappings require further evidence. Synthetic profiles, narratives, IDs, reference binding and bundle checks are partial. Full validation, provenance, encryption/decryption interoperability and external failure handling need independent acceptance.
- Authentication, RBAC, hospital isolation, encryption, audit, guarded API access and signing-key checks have evidence. MFA, secret rotation, controlled export and independent security assessment remain open. Patient search and clinical retrieval function. Indexes and async services exist. Load, scale and worker reliability remain open.
- Restore and selected retries/idempotency were tested. DR failover, continuous integration monitoring and manual downtime workflows require drills. Prescriptions require doctor approval. Allergy screening, amendments and medication administration have targeted coverage. No autonomous prescribing or clinically approved interaction engine is claimed.

### Sections 13–16 · Delivery decisions

The named SRS, ERD, API Contracts Word files and combined baseline ZIP were not located in the checkout. Obtain and reconcile those originals first. SQL DDL, indexes, constraints, seed tools, Pydantic validation, OpenAPI generation, RBAC, API tests, CI/CD files and deployment instructions exist. Complete the data dictionary, Alembic history, versioned exported OpenAPI contract, authentication and permission inventory, error catalogue and negative contract matrix.

Prepare both licensed requirement masters, objective and evidence mappings, departmental checks, audit templates, CAPA and acceptance matrix. Complete official ABDM spec pinning, sequence diagrams, FHIR coverage, consent lifecycle, callback trust, secure transfer, Sandbox scenarios and approval gates. No Antigravity prompt pack was verified. Review any automation prompts against the frozen contracts before use. Prioritize one independently testable module at a time. No transcript beyond the supplied checklist was assumed.
