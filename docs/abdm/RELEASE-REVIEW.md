# ABDM release review

## Baseline and scope

This is an internal control for provider HMIS releases. It does not establish NHA approval. The source comparison covers 46e6f97 through 52d14b7 and the local discovery fix. It assesses the cumulative code, without certifying each historical deployment. The ABDM and FHIR modules were stable across that comparison, while their upstream clinical, registration, staff, billing and access paths changed.

[Case inventory](CASES.csv) records 319 cases, all formally unrun. The provisional private scope contains 155 mandatory, 14 conditional, 139 optional, 10 outside scope and one unmarked. Reconfirm scope and resolve the unmarked case with the current NHA matrix. The installed skills and [earlier verification](VERIFICATION.md) are historical guidance.

## Regression evidence and gaps

| Area | Evidence to repeat | Remaining check before enabling external exchange |
| --- | --- | --- |
| Registration, demographics and M1 | test_stage4_m1 and test_m1_mandatory. Preserve local UHID care when ABHA is off. Review identity matching and profile sharing on demographic edits. | Validate identity and consent flows against current Sandbox contracts. |
| EMR, prescriptions, M2 and FHIR | test_stage5_m2 and test_abdm_prescription_export. A locally signed visit may have empty diagnosis codes. The discovery fix excludes that consultation while preserving an eligible signed prescription. | Validate complete bundles and terminology against the accepted profile version. Confirm linking OTP delivery and acknowledgement. |
| Gateway and HIP callbacks | test_stage3_gateway and test_hip_callback_preflight. Check hospital binding, replay and denial paths. | callback_trust.py has no active trusted profile. Keep live callbacks blocked until issuer, audience, keys, consent signatures, peers and destination rules are confirmed and tested. |
| M3 and clinical access | test_stage6_m3 and test_stage1_security. Review patient binding, staff deactivation, access changes, revocation, expiry and retention. | Verify cross-system consent withdrawal, denial and retention evidence. |
| Staff, facility and M4 | test_stage7_m4. Keep local employment and role changes separate from registry verification. | Confirm HFR, HPR and bridge mapping with authorized registry evidence. |
| Appointments, billing, IPD and pharmacy | test_mvp_regression and frontend access checks. Review service dates, patient and provider attribution, masked exports, cashier scope and internal charging. | Recheck any new shared fields or record types against applicable consent and FHIR profiles. |

Local run after the fix passed 211 backend tests with zero skips, migration replay, restricted-role checks and a synthetic pre-010 restore. Frontend access tests passed 19 of 19 and the build succeeded. No external Sandbox run, full FHIR validator, independent audit or live restore was performed.

## Release procedure

1. Compare the candidate with the deployed SHA. Record indirect consumers, relevant NHA document versions, review date, case IDs and exceptions. Recheck [NHA guidance](https://docs.abdm.gov.in/docs/hiecm/v3/getting-started/build-with-ai) and [NRCeS profiles](https://www.nrces.in/ndhm/fhir/r4/profiles.html) before relying on a snapshot.
2. Add positive and negative synthetic tests for changed contracts. Include stale queue tokens, follow-up visit identity, financial exports and IPD or medicine records whenever those paths change. Prevent cross-hospital access, unauthorized sharing and sensitive log output.
3. Run python scripts/run_mvp_regression.py with disposable local Docker services and no skips. Run frontend access tests and build as in the workflow. Require the GitHub check on main after it has run successfully. Have a reviewer inspect the impact assessment separately.
4. Rehearse affected daily workflows on Pilot with integrations off. Block promotion for regressions or unresolved data exposure. Verify the latest recoverable backup and rollback target and monitor sign-in, registration, visits and payments after release.
5. Keep Brevo and external ABDM exchange disabled. For a separately authorized integration release follow the [Sandbox checklist](SANDBOX-CHECKLIST.md), reconcile current cases, complete applicable validation and security review, and retain redacted evidence per release. Never infer clearance from offline results.
