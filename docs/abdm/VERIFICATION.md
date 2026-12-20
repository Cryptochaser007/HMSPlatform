# Stage 1 verification record

**2026-12-14 · Hold live ABDM enablement.** The local review covered provider workflows and the installed case catalogue. It found blocking behavior even though the focused regression tests passed. This review grants no clinical release or certification approval.

## Basis

- HMSPlatform commit `5794a2dea73a96d3554678c5758d6564f1bf6498`. Local tracking showed three commits ahead. No remote fetch or hosted inspection.
- NHA integrators assistant 0.11.1, catalogue 2026.09.16. Gateway and FHIR references supplement M1–M4. The current Docs MCP was unavailable. Treat path discrepancies as items to reconcile. The two repository skills reference the installed plugin without redistributing its scripts or workbooks.
- The pending EMR changes include a gated ABDM History tab and remove a sample address from the HIU panel. The edited EMR mounts the panel without passing the selected patient's ABHA. Verify that switching encounters clears the previous timeline and binds the correct patient. Pending changes to EMR, billing, migration 010 and other files were excluded from the committed test run.

## Scope reconciliation

[CASES.csv](CASES.csv) contains the case ID, assumed private applicability, group, report anchor and formal run status. M1 uses each functionality's Government/Private table, cross-checked against the plugin's functionalities index. The other modules use their respective test-matrix files. The audit maps implementation evidence by journey. The CSV is a coverage inventory, not a completed functional workbook.

| Module | Mandatory | Conditional | Optional | Outside private scope | Unmarked | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [M1](M1-READINESS.md) | 31 | 1 | 58 | 10 | 0 | 100 |
| [M2](M2-READINESS.md) | 13 | 0 | 0 | 0 | 0 | 13 |
| [M3](M3-READINESS.md) | 16 | 0 | 0 | 0 | 0 | 16 |
| [M4](M4-READINESS.md) | 95 | 13 | 81 | 0 | 1 | 190 |
| Total | 155 | 14 | 139 | 10 | 1 | 319 |

All formal results remain unrun. Preserve the original suffixed bridge IDs. The M4 identity row labelled (unassigned) has no ID in this snapshot.

## Local tests

A disposable export of the commit contained only backend application and test Python files plus pyproject.toml. The child used Python 3.12.13, pytest 8.3.0, pytest-asyncio, ephemeral synthetic keys, no inherited application credentials or environment files, no pytest cache, and a Python audit hook denying external socket connections and name resolution. Windows asyncio needed its local loopback socket pair. Initial restricted runs blocked that setup. The isolated rerun permitted that internal pair and completed.

| Pytest selection under backend/tests | Passed | Skipped |
| --- | ---: | ---: |
| test_abdm_gateway_routing.py | 8 | 0 |
| test_hip_callback_preflight.py | 1 | 0 |
| test_abdm_prescription_export.py | 23 | 0 |
| test_abdm_v3_and_wasa.py | 6 | 0 |
| test_m2_link_confirmation.py | 3 | 1 |
| test_stage1_security.py · test_abdm_routes_fail_closed_when_disabled | 1 | 0 |
| Total | 42 | 1 |

The skip was test_m2_link_success_failure_and_replay. No disposable PostgreSQL instance was supplied. The mounted HIP test uses stubbed SQL results, Redis, gateway keys and transport. It does not verify deployed RLS, gateway acceptance or Consent Manager signatures. The disabled-route test includes status and refusal checks across both prefixes. M1 staff-auth overrides, baseline application flows, browser journeys, PostgreSQL migrations, external providers and full FHIR package validation were outside this run.

## Additional synthetic probes

| Input | Observed at service boundary | Required behavior before enablement |
| --- | --- | --- |
| Empty mapping to ABHAService._parse_profile | KYC status VERIFIED | Reject or keep unverified |
| HPRService.verify_doctor with a simulated registry timeout | is_verified true | Unavailable, never newly verified |
| HFRService.get_facility_profile with a simulated registry timeout | is_active true | Unavailable, never newly activated |

The two registry probes used an AsyncMock client in Sandbox mode whose request method always raised TimeoutError before transport. These observations demonstrate returned values only. No hospital, doctor or patient record was persisted.

## Decision order

1. Remove false identity or registry success and require proof on every write. Do not enable real links until the challenge checks also pass.
2. Verify tenant-bound callbacks, Consent Manager signature, replay and durable delivery. Complete the missing HIU consent and retention controls.
3. Reconcile remaining case groups, verify stored clinical documents, and test the frozen candidate across both hospitals. Use the [Sandbox checklist](SANDBOX-CHECKLIST.md) only within the stated approval boundaries.
