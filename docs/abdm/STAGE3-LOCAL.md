# Stage 3 · Gateway authentication and callback handling

14 December 2026 IST · Local working tree on 5794a2d, including the earlier MVP work. Keep ABDM disabled for the MVP. No hosted environment or Sandbox was used.

**Live callbacks are blocked.** [The trust provider](../../backend/app/abdm/callback_trust.py) deliberately returns no live profile. An otherwise well-formed gateway token reaches HTTP 503 until a reviewed profile is available. Credentials alone will not unlock this path. The tests supply temporary RSA keys for gateway JWTs and an Ed25519 signature over synthetic JSON for consent. Neither the signing convention nor the test keys may be copied into the application.

## Local controls and evidence

| Area | Implemented behavior |
| --- | --- |
| Gateway | Require an allowed source and one bearer credential in live modes. Validate the signing key, issuer, audience, expiry and time bounds. Limit forced key refresh on an unfamiliar key ID. Retry an outbound authentication failure once with the original request ID. |
| Hospital scope | Stateful callbacks resolve exactly one active hospital in the bridge environment using the appropriate HIP or HIU header. Use the restricted database role and transaction-local hospital context. The synthetic mounted test exercises two hospitals, route aliases and rejection of a mismatched facility. |
| Replay | [Migration 013](../../backend/migrations/013_abdm_callback_receipts.sql) adds HIU lookup and forced RLS for receipt hashes. The runtime can read and insert receipts. The wrapped endpoints separate hospital, environment, operation and request ID. Exact retries skip completed work, conflicting content returns 409 and simultaneous delivery returns 503 for retry. HIP transfers also check transaction ID. Care-context confirmation retains its own pending-request logic. |
| Linking | Match the original request and ABHA address before consuming the encrypted pending record in Redis. Reject another hospital's confirmation and reuse of a consumed request. Live patient-initiated link challenges remain blocked until OTP verification is implemented. |
| Consent | Removed the raw callback HMAC fallback for consent. Validate signed grants through the trusted verifier and check again before HIP export. A single HIU grant notification leaves the request pending until the signed artefact matches the request and patient. A failed acknowledgement cannot undo a committed revocation. |
| Delivery | Bind the receiving HIU to a trusted HTTPS destination before HIP export. Send no gateway credentials and do not follow redirects. Direct inbound peer transfer awaits independent sender and transaction verification. Multiple artefacts remain blocked. |

## What still needs evidence

The public NHA [HIP consent notification](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/08-m2-post-v3-consent-request-hip-notify) and [health information request](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/09-m2-post-v3-hip-health-information-request) describe distinct messages. Both v3 handlers now return HTTP 200 for accepted requests. The [token callback](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/01-m2-post-v3-hip-token-on-generate-token) correlates the response to the original request separately from its delivery ID. The five-minute freshness limit is a local policy.

The installed NHA documentation snapshot and public references did not establish every trust input. The NHA Docs MCP was unavailable. Before live testing obtain authoritative issuer and audience values, signing-key discovery and rotation rules, the Consent Manager signature format, exact signed bytes, trust chain and signed positive and negative examples. Confirm gateway ingress and proxy handling, M3 payloads and the permitted HIU destinations separately.

Receipts protect database work. An external acknowledgement, transfer or Redis operation can succeed before the database commits. Durable outbound retries and recovery from interrupted deliveries remain open. Reconcile payload paging, checksums and key material with the [direct transfer contract](https://docs.abdm.gov.in/docs/hiecm/v3/api/m2/endpoints/m2-callbacks/10-m2-post-health-information-transfer) before M2 exchange. No milestone acceptance is claimed.

## Verification results

- Full backend suite passed 133 tests in 98.77 seconds with zero skips, including the [mounted gateway journey](../../backend/tests/test_stage3_gateway.py) and [HIP authorization checks](../../backend/tests/test_hip_callback_preflight.py).
- Synthetic database rehearsal passed migration replay through 013, restricted role checks and restoration of the pre-010 snapshot.
- Ruff passed. Mypy reported no issues across 132 files, with two informational notes on untyped test functions.
- All 13 frontend access and session tests passed. TypeScript and the Vite production build passed. These checks do not include a hosted browser session.

## Reproduce locally

Use the Stage 2 environment and local Docker with the PostgreSQL 17 and Redis 7 images available. Run from the repository root. Add `--gateway` to the first command for focused checks. Tests use synthetic records and loopback services. The runner rejects skipped tests.

```powershell
.\.venv-stage2\Scripts\python.exe -B scripts/run_mvp_regression.py
.\.venv-stage2\Scripts\python.exe -B -m ruff check backend scripts/run_mvp_regression.py --no-cache
.\.venv-stage2\Scripts\python.exe -B -m mypy backend scripts/run_mvp_regression.py --cache-dir=nul
node frontend/tests/mvp-access.test.cjs
Set-Location frontend
.\node_modules\.bin\tsc.cmd --noEmit
npm.cmd run build -- --outDir (Join-Path $env:TEMP ("hms-mvp-build-" + [guid]::NewGuid().ToString("N")))
```
