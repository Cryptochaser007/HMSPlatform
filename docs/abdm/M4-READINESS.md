# M4 · Health facilities and professionals

**Historical audit.** The findings below predate [Stage 7 local remediation and tests](STAGE7-LOCAL.md). Live registry access remains blocked. The 190 snapshot rows include 95 mandatory, 13 conditional, 81 optional and one without a case ID. [Index](CASES.csv) groups them by journey. No live registry or facility was accessed.

## Search

Nine facility search cases. [Facility lookup](../../backend/app/abdm/hfr_service.py#L28) gets a profile by ID. Missing fields and exceptions produce sample facility details. With the transport stubbed to time out, the service returned an active facility. [Registry sync](../../backend/app/api/v1/registry.py#L67) derives the persisted status from that flag. Test zero, multiple, suspended, unknown, partial and unavailable results. No unavailable response may create a verified or active entry.

## Facility

54 registration cases across demographic, program, infrastructure and submission groups. [Registration](../../backend/app/abdm/hfr_service.py#L56) returns an input or fixed ID locally. No complete tracking-ID journey was found. Require validated registry master data, draft persistence, conditional fields, review, explicit submission, external status and reconciliation without duplicate registration.

## Update

54 update entries. Syncing a local profile does not establish a remote edit. Verify ownership, authorized differences, registry validation, version conflicts, submission status, failed update recovery and preservation of the last verified profile. Keep ordinary HMS hospital onboarding independent.

## Bridge

12 linkage entries. No complete facility-to-bridge workflow was found. Verify exact HIP and HIU service types, facility ID, bridge identity, authorized link, readback and deactivation. Support controlled portal evidence when applicable. Test that two hospitals cannot share the wrong facility credentials. Retain snapshot IDs with the `#2` suffix. Resolve facility linkage before external M2 or M3 testing.

## Identity

Ten profile rows include the unnumbered workbook item. Confirm its disposition with the current workbook. No complete professional identity creation, registry-specific verification, token handling and recovery journey was established. Keep local staff IDs distinct from external professional IDs.

## Registration

48 professional registration entries. [Doctor lookup](../../backend/app/abdm/hpr_service.py#L28) marks responses verified and returns a simulated verified professional on exceptions. A synthetic timeout reproduced this. [Sync](../../backend/app/api/v1/registry.py#L84) can write VERIFIED. Require authoritative positive evidence, matching identity and registry status. Test timeouts, incomplete responses, negative status, incorrect council and retries. Never substitute a sample specialty or qualification. Add the applicable registration flow, master-code selections, contact verification, registry token and final result handling.

## Professional

Two fetch/update entries. Search currently returns a constructed record. Verify authoritative fetch, tenant ownership, update approval and later readback. Check suspended and stale profiles cannot authorize clinical export. Existing doctor roster management remains a separate HMS function.

## Upload

One document entry. No complete professional-document submission journey was identified. Confirm whether it applies to the chosen provider type. Require approved file formats, size/content checks, scoped access, retention and verified submission outcome. Test synthetic files only.
