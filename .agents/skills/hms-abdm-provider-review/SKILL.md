---
name: hms-abdm-provider-review
description: Audit HMSPlatform against the NHA provider milestones M1 through M4, Gateway and NRCeS FHIR. Use for readiness, functional case mapping and contract gap reviews.
---

# Review a provider milestone

Start at [the integration plan](../../../INTEGRATION-PLAN.md). Resolve the requested revision and list worktree differences separately. Use `git show <revision>:<path>` to avoid mixing releases. Default to a source-only review. No environment survey, real credentials, patient files, Sandbox requests, settings changes or writes are needed.

Use the installed `abdm-integrators-assistant` skills by name. Read the relevant SKILL.md and only the references required for the journey. Compare the installed catalogue date to current NHA guidance when accessible. If unavailable, use the [case index](../../../docs/abdm/CASES.csv) as a dated fallback, flag the limitation and leave uncertain contracts unresolved. Do not run the plugin's build or formal test commands during an offline audit.

| Scope | NHA skill and reference | Repository trace |
| --- | --- | --- |
| Shared | `abdm-gateway` integrate | main.py and api/v1/router.py mounts, abdm/client.py, config.py and callbacks.py through core/database.py and tenant_context.py |
| M1 | `abdm-m1` foundations, run and relevant functionalities | AbhaPortal, registration, api/v1/abdm.py and abdm/abha_service.py through verified patient mapping |
| M2 | `abdm-m2` test-matrix and integrate, `abdm-fhir` audit | callbacks, care_context_linking, hip_service, services/ipd_abdm, utils/fhir and migrations 011–012 |
| M3 | `abdm-m3` test-matrix and integrate | HIULongitudinalPanel, hiu_service, key storage, consent and viewer authorization |
| M4 | `abdm-m4` test-matrix and integrate | api/v1/registry, hfr_service, hpr_service and hospital/staff mapping |

For each applicable case group identify the actor, route, authenticated facility, consent or verification evidence, durable result, UI effect, and negative test. Check actual mounted paths against the callback base. Separate staff and gateway authentication. Trace both success and rejection, including retries and another tenant. Verify simulation cannot create a real verification status. Treat HTTP acceptance as an intermediate step for asynchronous operations.

Report prioritized findings with revision, source anchors, missing evidence, next safe local test and external dependency. Distinguish implemented, simulated, tested locally, missing and awaiting external evidence. Never award a workbook pass from code or a test name. Exclude secrets and raw payloads. Stop at the requested review boundary.
