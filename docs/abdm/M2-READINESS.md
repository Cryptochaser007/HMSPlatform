# M2 · Hospital as record provider

**Stage 5 update, 15 December 2026.** See [local linking and transfer evidence](STAGE5-LOCAL.md) for the changes since this original Stage 1 audit. Retain the observations below as the baseline.

**Partial implementation. Keep external exchange disabled.** All 13 private cases are indexed in [CASES.csv](CASES.csv). The two linking journeys have different safety properties.

## Documents

Health_RECORD_CREATION_101 has a stored OPD export path, including signed prescriptions, and a separate discharge path. Diagnostic generation in the encounter simulator cannot serve as a clinical lab export. See [FHIR evidence](FHIR-VALIDATION.md). Require appropriate terminology, signed data, no fixture substitutions and correct record-to-visit links before sharing.

## Provider

HIP_INTI_LINK_504–506. [Token issuance and linking](../../backend/app/abdm/hip_service.py#L391) and [callback settlement](../../backend/app/abdm/care_context_linking.py#L68) support a pending ledger and correlated terminal states. [Migration 011](../../backend/migrations/011_abdm_hip_link_confirmation.sql) scopes lookup by environment, HIP and request. Tests ran for malformed outcomes and routing. The database replay test was skipped this run.

The [token callback](../../backend/app/abdm/callbacks.py#L321) can key Redis by patient reference alone and report success from token presence even without a matched cache write. The add flow can substitute a gateway access token when a patient link token is absent. Require the correct link authorization and pre-existing request bound to tenant, patient, mode and facility. Test callback-before-response, unknown reference, expiry, cross-tenant references and dispatch failure. Verify only the right pending rows change once. [IPD](../../backend/app/api/v1/ipd.py#L297) offers a manual link action. No automatic signed OPD link workflow was established. Define an eligible, consent-aware trigger independent of clinical save.

The [v3 action](../../backend/app/abdm/callbacks.py#L298) checks for a cached token before dispatch. The [legacy route](../../backend/app/abdm/callbacks.py#L269) calls the shared service without that token. Test both routes.

## Patient

USER_INIT_LINK_601–607. The PHR login, facility selection and final pull need external observation. [Discovery](../../backend/app/abdm/hip_service.py#L170) searches by supplied identifiers. Validate previously linked contexts, no records, contradictory identifiers and over-limit results. Do not claim an empty encounter list is a clinical record.

**Blocker.** [Initiation](../../backend/app/abdm/hip_service.py#L229) stages links and advertises an OTP. [Confirmation](../../backend/app/abdm/hip_service.py#L306) checks token length without demonstrating a match against an issued, unexpired challenge. It can mark rows linked and continue after storage errors. Require a durable challenge bound to patient, tenant, request and exact contexts, with bounded attempts and a single atomic consumption. Test wrong, expired, missing and reused challenges, restart and storage failure. No invalid case may emit a success response or change a row. The provider-initiated ledger does not protect this distinct flow.

## Notifications

HIP_INIT_NOTIFY_HIECM. The snapshot lists SMS deep-link and context notification operations and their callbacks. No corresponding complete dispatch-and-confirm path was found. Track request, acceptance, outcome and retry separately. Use a synthetic recipient and stub, then witness delivery and PHR navigation only when authorized.

## Exchange

HIP_INIT_SHARE_CARECONTEXT. [Mounted HIP tests](../../backend/tests/test_hip_callback_preflight.py#L113) exercise live-mode stubs for authentication, hospital resolution, scope, revocation and encrypted transfer. [Transfer](../../backend/app/abdm/hip_service.py#L605) checks role, patient, links and dates. It builds a single page, emits empty checksums, pushes synchronously and sends a status notification. Confirm current checksum, page and error semantics. Validate destination trust, prevent delivery after revocation or an expired window and make retries durable. Use independent recipient fixtures to verify interoperability. The local HMAC test cannot establish a valid Consent Manager signature. See [contract blockers](CALLBACK-CONTRACTS.md).
