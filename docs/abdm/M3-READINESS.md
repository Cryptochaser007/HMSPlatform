# M3 · Hospital as record requester

Historical Stage 1 assessment. See [Stage 6 local evidence](STAGE6-LOCAL.md) for the encounter-bound viewer, callback changes and remaining live blockers.

**Blocked for live retrieval.** All 16 indexed entries apply to the assumed private track. The snapshot marks eight viewer cases optional for government and mandatory for private. No end-to-end HIU consent flow was verified.

## Request

HIU_FLOW_102–104. [Doctor panel](../../frontend/src/components/emr/HIULongitudinalPanel.tsx#L81) and [service](../../backend/app/abdm/hiu_service.py#L104) submit purpose, date range and record types. The [request route](../../backend/app/api/v1/abdm.py#L233) can substitute a fixed registration number. The service uses configured HIU identity and a 30-day erase time. Require verified requesting clinician, actual tenant HIU, explicit permitted expiry and the correct selected patient. Remove synthetic identity fallbacks. A pending UI edit removes the sample address in the panel, but is absent from the baseline.

The service assigns a local ID while waiting. Reconcile the gateway's actual consent request ID through on-init and status callbacks. Test request edits, listing, retry and rejection. In MOCK, consent is immediately simulated as granted. It cannot demonstrate requested, PHR notice or user approval states.

## Denial

HIU_FLOW_105. [Notification processing](../../backend/app/abdm/hiu_service.py#L225) defaults missing status to GRANTED. Reject malformed notifications and unknown statuses, require a matched request and verified signature, and keep denied requests inaccessible. Prove denial cannot be undone by a stale grant. Fix the [callback session](CALLBACK-CONTRACTS.md) before relying on notification tests.

## Grant

HIU_FLOW_106–114. The service retains a payload list but promotes the first artefact ID to the request row. [Fetch](../../backend/app/abdm/hiu_service.py#L323) checks granted status. [Consent lookup](../../backend/app/abdm/hiu_service.py#L528) does not return the verification flag, role or erase time. Bind each artefact independently to the correct HIU, patient, HIP, record types, purpose, contexts and time limits. Test one request with two grants and only one later revoked.

A generated local transaction ID keys encrypted short-lived Redis material. The outbound body uses a separate request ID. No durable reconciliation with the returned transaction was found. [Receive](../../backend/app/abdm/hiu_service.py#L409) lacks a resolved hospital dependency and its key record lacks consent and tenant identifiers. The process-local timeline uses [tenant_cache_key](../../backend/app/core/tenant_context.py), which uses an unassigned namespace without hospital context. The receipt precedes durable persistence. Require verified transaction-to-tenant binding, a consent recheck per page, idempotent complete storage and acknowledgement after success. Test reordered pages, missing content, wrong patient, restart and another tenant requesting the same address.

For each viewer entry 107–114 verify the actual record type, provenance, supported rendering and access in the applicable workbook. The snapshot repeats a generic expected result across those rows. Do not infer eight distinct profiles from their numbers.

## Expiry

HIU_FLOW_301. A key TTL is insufficient to expire consent or remove cached health information. Test before, at and after the permitted boundary on fetch, inbound transfer and timeline access. Require retention enforcement and auditable removal.

## Revocation

HIU_FLOW_201–202. [Timeline reads](../../backend/app/abdm/hiu_service.py#L525) return cached records without rechecking each grant. Revalidate at read time, terminate outstanding transfers and prevent stale access across workers. Test a cached record after revocation and a late delivery after cancellation. Witness PHR revocation only during an authorized run.
