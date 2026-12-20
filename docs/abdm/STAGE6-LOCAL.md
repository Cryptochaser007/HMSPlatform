# Stage 6 · Requesting external records in Doctor EMR

**15 December 2026 IST · Local review only.** This work builds on the existing working tree at `5794a2d`. The [initial M3 audit](M3-READINESS.md) describes the older implementation. No hosted database, external ABDM service or real patient was used. Live retrieval stays blocked.

## What to review

| Step | Expected behavior |
| --- | --- |
| Ask | During an active consultation, the assigned, verified doctor selects record types, a past date range and a future erase time. This build supports view-only care management and a maximum 30-day request lifetime. The hospital, registered clinician and verified ABHA come from the visit. A typed ABHA address cannot select a different patient. |
| Wait | A local request stays pending until a correlated on-init callback identifies the gateway request. The doctor can request a status update. A positive status or notification alone never releases records. |
| Authorize | Each provider artefact gets an independent fetch ID. The server checks the signature, consent ID, patient, HIU, provider, purpose, care contexts, dates, expiry and allowed types. Denial closes the request. Revocation can close one provider grant while leaving another accessible. |
| Receive | The gateway's acknowledged transaction binds to the grant and its encrypted ephemeral key. A push must pass gateway authentication and independent sender verification. The receiver checks page bounds, authenticated decryption, wire checksum, record references and provenance. A partial set stays hidden. Replayed pages cannot duplicate records, and a lost completion acknowledgement can be retried after commit. |
| Review | The viewer lists each grant and shows authorized clinical summaries by provider. It rechecks access on reads and refreshes while visible every 15 seconds. It clears records on a failed refresh, when hidden or expired, and after 30 seconds without successful revalidation. Browser timer behavior needs an interactive test. |
| Retire | Revocation removes encrypted records, key material and the signed grant. Expired access is denied on the server. A successful viewer request runs hospital cleanup. `sweep_hospital(hospital_id)` supports cleanup without an open viewer. The signed grant, keys and clinical projection are separate from request identity, which has its own deadline. Audit entries record retirement without clinical text. |

## Implementation and compatibility

- [Migration 016](../../backend/migrations/016_m3_hiu_exchange.sql) adds three forced-RLS tables for requests, individual grants and pages. [Storage](../../backend/app/abdm/m3_store.py) keeps encrypted identities, signed details, private keys and clinical projections. Earlier HIP records remain untouched. Historical HIU rows lack verified encounter binding and cannot authorize this viewer.
- [HIU service](../../backend/app/abdm/hiu_service.py), [document checks](../../backend/app/abdm/m3_documents.py), [callback routes](../../backend/app/abdm/callbacks.py), [trust boundary](../../backend/app/abdm/callback_trust.py) and [path definitions](../../backend/app/abdm/config.py) handle request, decision, artefact, transaction and page correlation. No runtime settings or live trust anchors were added.
- [Staff routes](../../backend/app/api/v1/abdm.py) now require an encounter on consent, listing and fetch. Records use `GET /api/v1/abdm/hiu/records?encounter_id=…`. The address-based route returns HTTP 410 when authorized. The application no longer creates automatic MOCK grants or example longitudinal records.
- [Doctor EMR](../../frontend/src/pages/DoctorEMR.tsx), [history panel](../../frontend/src/components/emr/HIULongitudinalPanel.tsx), [API client](../../frontend/src/services/api.ts) and [types](../../frontend/src/types/index.ts) must ship together with the backend after migration review.

## Evidence

| Local check | Result on 15 December 2026 |
| --- | --- |
| Full backend suite with the pinned NRCeS package | 164 passed in 142.45 seconds, including 8 M3 tests. Zero skips |
| Restricted role, migration replay and pre-010 restore | Passed in disposable databases, including forced RLS on all three new tables and checks on runtime privileges |
| Ruff and mypy | Passed, 141 files checked by mypy. Two informational notes about untyped functions in the earlier gateway tests |
| Frontend offline component checks | 19 passed including closed initial state, grant-specific buttons and escaped clinical text |
| TypeScript and Vite | Passed. The build used a temporary output directory |

The [offline runner](../../scripts/run_mvp_regression.py) copies allowlisted source files into a temporary directory, blocks external Python network access, and uses disposable PostgreSQL 17 and Redis 7. It applies candidate migrations twice and restores the pre-010 synthetic snapshot in another database. The pinned NRCeS 6.5.0 package supplies existing targeted export checks. This run does not validate every incoming document against a full FHIR validator.

See [M3 integration tests](../../backend/tests/test_stage6_m3.py), [gateway tests](../../backend/tests/test_stage3_gateway.py), [tenant tests](../../backend/tests/test_stage1_security.py) and [frontend smoke tests](../../frontend/tests/mvp-access.test.cjs). Run the local runner with `--gateway` for the narrower suite or omit that flag for all tests. Use `--nrces-package` with the pinned local archive for the profile checks.

## Before live use

1. Reconcile callbacks, acknowledgement shapes, failure handling and the peer authentication mechanism against authoritative NHA fixtures. The installed M3 skill snapshot was available. The live Docs MCP and current public M3 reference could not be verified here. The test sender proof is synthetic and appears only in tests.
2. Confirm provider identifiers and external care-context conventions. These fixtures require matching HIP and organization identifiers, matching patient and encounter references, a verified ABHA number, one document per page and zero-based page numbering. Other provider conventions require explicit verification. The four synthetic projections cover prescription, OP consultation, discharge and diagnostic summaries. The diagnostic fixture supplies bound references and a historical issue time. Standalone diagnostic export remains separate.
3. Schedule and monitor per-hospital cleanup before enabling live retrieval. An idle hospital has no automatic sweep in this local change. Rehearse expiry and backup retention, callback redelivery and delayed or lost outbound requests. The current implementation depends on callback redelivery for lost acknowledgements.
4. Check patient approval and revocation in the PHR app, the live clinician viewer, and the applicable private-track workbook in an authorized run. No formal M3 case is marked passed.

Pause for review before M4.
