# Stage 5 · Hospital record linking and FHIR exchange

**15 December 2026 IST · Local synthetic review.** The working tree builds on `5794a2d` and includes the earlier local work. No pilot, production, live patient, SMS provider or Sandbox service was used. Keep external ABDM exchange disabled. Formal M2 cases remain unrun.

## What changed

| Journey | Implemented and exercised locally |
| --- | --- |
| Provider linking | The staff routes check the verified hospital patient and address. A token request uses the patient’s recorded demographics. A correlated callback populates encrypted, facility-bound Redis state. Reuse is limited to the current 30-minute cache window. The staff route derives visit labels and type from completed encounters. A patient token goes in the linking header. Pending provider links still need the matching callback. A staff-supplied IPD token cannot replace server authorization. |
| Patient linking | Discovery requires a verified ABHA mapping, demographics and matching verified identifiers. It offers up to 20 eligible completed OPD visits and excludes pending or linked visits. The server rejects other patients, hospitals, transactions and visits. Staff cannot use a registration placeholder as a clinical record. |
| OTP | A delivery adapter receives the registered mobile and a fresh six-digit code. Without an adapter the endpoint returns 503. Tests replace this adapter in memory. Migration 015 stores encrypted evidence in a forced-RLS table. The discovery window lasts ten minutes. The OTP window lasts five minutes with up to five failed attempts. Redis limits sends per hospital and patient. Successful confirmation consumes the challenge. Redelivery of a completed callback cannot create another link. |
| Clinical documents | Signed prescriptions carry prescribed quantity, route, timing, instructions and substitution choice. Consultations include the latest eligible finalized SOAP note by the attending clinician, coded diagnoses, recorded vitals with units and signed medicines. Draft notes stay excluded. OPD and discharge documents use typed references and XHTML narratives. |
| Consent | A transfer requires the signed grant, matching patient, hospital, HIP, mode, confirmed link, applicable document types, requested dates and trusted destination. A supplied patient reference must match. Tests also exercise revoked grants and invalid recipient key parameters. |
| Delivery | Each document gets its own page, ephemeral key pair and nonce. The transport uses the documented plaintext checksum for compatibility and AES-GCM for authenticated encryption. The PHR bearer is restricted to an independently pinned exact URL. Tests use only reserved synthetic destinations. A durable acknowledgement, each accepted page and the final notification have separate receipts. If notification fails, redelivery retries the notification. Changing the recipient keys on a retry is rejected. |

## Evidence and reproduction

| Local verification | Result |
| --- | --- |
| Final backend run with profile archive | 156 passed, 0 skipped in 114.36 seconds, including 11 Stage 5 tests |
| Frontend access regression | 17 passed, 0 skipped. No frontend edits or interactive browser run |
| Database | Applied through 015, replayed 010–015, checked forced RLS, restricted grants, the unchanged encrypted canary and the pre-010 restore |
| Static checks | Ruff passed. Mypy found no issues across 138 files and printed two advisory notes for untyped tests |

Use the existing local Docker runner with the [NRCeS package](https://www.nrces.in/ndhm/fhir/r4/downloads.html) downloaded separately. Pass the path to the archive. The runner checks the SHA-256 digest and copies it into the isolated test directory. It never uploads a document. Running without the archive retains the structural assertions and omits the profile snapshot checks.

```powershell
.\.venv-stage2\Scripts\python.exe -B scripts/run_mvp_regression.py --nrces-package $packagePath
.\.venv-stage2\Scripts\python.exe -B -m ruff check backend scripts/run_mvp_regression.py --no-cache
.\.venv-stage2\Scripts\python.exe -B -m mypy backend scripts/run_mvp_regression.py --cache-dir=nul
node frontend/tests/mvp-access.test.cjs
```

The full run includes the IPD discharge case. The shorter `--gateway` selection omits IPD. The disposable PostgreSQL and Redis instances use local loopback ports, isolated test credentials and a restricted database role. The application exercises the mounted FastAPI routes with cookie-authenticated staff and stub gateway trust. Fixtures insert synthetic clinical rows through the disposable owner connection. The gateway transport, signing authority, OTP delivery and recipient are synthetic. The full run also covers clinical workflows with ABDM disabled.

The [offline checks](../../backend/tests/nrces_offline.py) examine application-generated PrescriptionRecord, OPConsultRecord and DischargeSummaryRecord bundles after decryption. They check Composition ordering, unique entry URLs, typed reference resolution, XHTML and selected unsliced cardinalities and fixed fields from the NRCeS 6.5.0 snapshots. The pinned package SHA-256 is `41fa99955adbd1983a235d7c7136b30f423ce34ff541d86b354d95b7704527d4`. A negative test distinguishes an absent optional container from a missing mandatory child. Full HL7 validator, FHIRPath, terminology and slice validation remain outstanding. An independent synthetic key derivation and decryption check covers a fixed test point and ciphertext tampering. Formal Fidelius interoperability still needs an external partner fixture.

## Review locations

- [Discovery and OTP](../../backend/app/abdm/m2_linking.py), [session migration](../../backend/migrations/015_m2_link_sessions.sql), [mounted routes](../../backend/app/abdm/callbacks.py) and [replay evidence](../../backend/app/abdm/callback_receipts.py).
- [HIP service](../../backend/app/abdm/hip_service.py), [transfer checkpoints](../../backend/app/abdm/m2_delivery.py), [recipient policy](../../backend/app/abdm/callback_trust.py) and [transport](../../backend/app/abdm/client.py).
- [FHIR builders](../../backend/app/utils/fhir.py), [inpatient documents](../../backend/app/services/ipd_abdm.py), [IPD route](../../backend/app/api/v1/ipd.py) and [IPD schema](../../backend/app/schemas/ipd.py).
- [Stage 5 journeys](../../backend/tests/test_stage5_m2.py), [provider link confirmation](../../backend/tests/test_m2_link_confirmation.py), [consent preflight](../../backend/tests/test_hip_callback_preflight.py), [prescription export](../../backend/tests/test_abdm_prescription_export.py), [gateway tests](../../backend/tests/test_stage3_gateway.py), [discharge tests](../../backend/tests/test_ipd_center.py) and [runner](../../scripts/run_mvp_regression.py).

## Conditions before enablement

1. Obtain the [Stage 3 trust inputs](STAGE3-LOCAL.md), real callback fixtures, consent signature verifier and authorized PHR destinations. Keep credentials out of Git. The NHA Docs MCP was unavailable. The installed NHA skills and [public M2 reference](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2) guided this work.
2. Authorize an OTP delivery service, monitor delivery errors and schedule cleanup for expired session evidence. Verify the [patient-initiated journey](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/06-m2-post-v3-hip-link-care-context-init) with a PHR app. This implementation intentionally limits discovery to previously verified patients with eligible OPD visits. Broader discovery and paging beyond 20 visits need separate review.
3. Reconcile the [provider token lifetime](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/01-m2-post-v3-hip-token-on-generate-token), revocation, gateway timeouts, automated post-signing dispatch, SMS deep links and context notifications. Clinical signing remains independent of exchange. Staff must initiate provider linking in this build. Review older links without recorded facility and mode before rollout.
4. Confirm [transfer details](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/10-m2-post-health-information-transfer) with authorized fixtures. Retries require callback redelivery. A crash between recipient acceptance and receipt commit still requires recipient deduplication. A background delivery worker and end-to-end response budgets remain open.
5. Confirm record types for the registered provider. Standalone diagnostic export, mixed inpatient and outpatient requests, and a full profile validation run remain open. The current live-mode dispatcher refuses unsupported requests. No simulated record should be used as evidence of a formal milestone pass.

Pause for review before Stage 6. No commit, push, hosted migration, deployment or settings change is part of this stage.
