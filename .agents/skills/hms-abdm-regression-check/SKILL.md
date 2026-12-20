---
name: hms-abdm-regression-check
description: Plan or run authorized offline ABDM regression checks for HMSPlatform registration, EMR, IPD, billing, consent, registry, authentication or FHIR changes before a Pilot release.
---

# Check an HMS change

Read [the verification record](../../../docs/abdm/VERIFICATION.md) and [the integration plan](../../../INTEGRATION-PLAN.md). Identify the exact revision, changed journeys and NHA case groups. Use the [provider skill](../hms-abdm-provider-review/SKILL.md) for matching NHA references. A review request alone authorizes no deployment or external calls.

1. Separate a committed baseline from pending changes. For local execution isolate source, use ephemeral synthetic inputs, deny external HTTP, exclude environment files and remove inherited service credentials. Inspect fixtures first. Never point database tests at a shared database or Redis. Report skips.
2. With ABDM disabled verify both callback prefixes, registry and patient actions refuse exchange. Verify hospital signup, staff login, patient creation, appointments, OPD, EMR signing and PDF, IPD, inventory, billing, payment and logout remain usable across two tenants. Check that integration failure cannot duplicate a charge, block care or grant access. Record what actually ran.
3. Use synthetic gateway stubs on mounted routes. Preserve the real authentication, hospital resolution and permission dependencies. Stub external transport and session factories only where reported. Verify pending, refusal, replay, lost storage, revocation, conflicting identities and clock boundaries. Use an isolated restricted PostgreSQL role for RLS claims.
4. For clinical changes compare signed source records with generated bundles, references, narratives and permitted scope. Follow [FHIR checks](../../../docs/abdm/FHIR-VALIDATION.md). Never send patient records to a remote validator.
5. Report the exact fixture boundaries, checks, failures, skips and outstanding runtime evidence. Separate the decision to ship a disabled integration from an ABDM enablement decision. Stop on any wrong-patient, wrong-hospital, fabricated-verification or unauthorized-transfer result and report it.
