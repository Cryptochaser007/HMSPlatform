# Before an authorized Sandbox run

No operation on this checklist was authorized by the audit. Keep Pilot, Production and the eventual Sandbox test environment separate. Use only approved synthetic test identities and isolated storage.

## Now, offline

- [ ] Confirm private vs government entity, intended workflows, regional constraints, pilot hospital and applicable document types. Refresh the [NHA developer guidance](https://docs.abdm.gov.in/docs/hiecm/v3/getting-started/build-with-ai) and workbook version when available. Compare case IDs, optional choices and the unnumbered M4 item.
- [ ] Fix the identity, registry, patient-link verification and HIU consent blockers. Add tests with unavailable providers, wrong hospitals and ambiguous matches.
- [ ] Reconcile the [callback contracts](CALLBACK-CONTRACTS.md) and [FHIR outputs](FHIR-VALIDATION.md) with authoritative synthetic fixtures. Keep unverified exchanges blocked.
- [ ] Verify existing workflows while ABDM is disabled and while simulated dependencies fail. Include tenant isolation, encryption round trip, consent, audit log immutability, backup restore and rollback.
- [ ] Rehearse only the relevant migrations in dependency order against a disposable database. Verify data counts, permissions, RLS and idempotence. Migration 010 is pending in the working tree and outside the audited commit. Reconcile it with the clinical release before selecting the candidate.

## Later, with credentials and approval

- [ ] Use a dedicated restricted environment. Keep credentials in a secret store. Verify mode, DNS, TLS, callback routing, sender identity, monitoring and retries without exposing the staff portal or widening pilot access indiscriminately.
- [ ] Establish gateway access. Verify the registered bridge URL and correct test facility, HIP and HIU service links through the applicable registry or portal flow.
- [ ] Execute the current applicable M1–M4 cases on one identified build with a tester, including denial, expiry and replay. Supply OTPs privately. Verify PHR outcomes, actual callbacks, real interoperability and record accuracy.
- [ ] Retain redacted evidence in controlled storage, outside Git. Record build, case ID, route, timestamps, sanitized outcome, reviewer, defects and retest. Do not record raw callback bodies, patient identifiers, tokens or authorizations.
- [ ] Resolve findings and complete the applicable external assessment, security and NHA exit process. Obtain separate production approval and rehearse a disable-and-rollback plan. Sandbox credentials confer no Production authorization.
