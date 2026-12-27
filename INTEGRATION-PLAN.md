# HMSPlatform provider integration plan

See the [current release review](docs/abdm/RELEASE-REVIEW.md) before planning upgrades.

Reviewed 2026-12-14 (IST) against `5794a2dea73a96d3554678c5758d6564f1bf6498`. The assumed track is a private HMIS acting as HIP and HIU with registry integration. Confirm entity type and applicable cases with NHA before formal testing. PHR product milestones P1–P4 and payer integration are outside this review.

## Local review status

**Stage 8 local regression passed on 2026-12-15. Hold live ABDM enablement.** [Candidate 125f5d3a201b](docs/abdm/STAGE8-LOCAL.md) is frozen locally for review. Seven of ten steps have passed local checks. Stage 3 still needs authoritative trust inputs. The case inventory matches the installed catalogue only. All formal NHA cases remain unrun.

Stage 1 covered repository review skills and an offline audit. Stage 2 covers local stabilization and regression testing with synthetic data. Neither authorizes a hosted migration, network integration, registry submission or deployment. Keep clinical operations independent of the ABDM switch. A skill is developer guidance and has no place in the clinical request path.

| Step | Status | Exit evidence or required result |
| --- | --- | --- |
| 1. Integrate local review skills and assess the provider scope | done | 2026-12-14 · [Provider review](.agents/skills/hms-abdm-provider-review/SKILL.md), [regression review](.agents/skills/hms-abdm-regression-check/SKILL.md), four milestone reports, 319 indexed entries, 42 local tests passed and 1 skipped |
| 2. Establish the clinical release baseline | done | 2026-12-14 · [Two-hospital regression, role checks and synthetic migration replay and restore](docs/abdm/MVP-REGRESSION.md). Recheck against the reviewed release before promotion |
| 3. Gateway and callback boundaries | reviewed locally, live trust blocked | 2026-12-14 · [Mounted routes with isolated storage](docs/abdm/STAGE3-LOCAL.md). Repeat [contract checks](docs/abdm/CALLBACK-CONTRACTS.md) with authoritative signed fixtures before accepting live traffic |
| 4. M1 | reviewed locally | 2026-12-15 · [Synthetic identity, linkage, conflict and registration counter checks](docs/abdm/STAGE4-LOCAL.md) passed with stubs. Live M1 verification remains pending |
| 5. M2 and FHIR | reviewed locally | 2026-12-15 · [Provider and patient linking, retries, consent, three FHIR document types](docs/abdm/STAGE5-LOCAL.md). Targeted profile checks passed. Full validator and live exchange remain pending |
| 6. M3 | reviewed locally | 2026-12-15 · [Multi-provider grants, encrypted transfer, retention and encounter isolation](docs/abdm/STAGE6-LOCAL.md). Synthetic trust only. Live callbacks and viewer verification remain pending |
| 7. M4 | reviewed locally | 2026-12-15 · [Facility and professional evidence, scoped drafts and separate HIP and HIU readbacks](docs/abdm/STAGE7-LOCAL.md). Synthetic connector only. Live onboarding, document upload and registry trust remain pending |
| 8. Freeze a candidate | frozen locally, awaiting review | 2026-12-15 · [Source manifest, frontend build and regression results](docs/abdm/STAGE8-LOCAL.md). Compare the current authorized NHA workbook before formal testing |
| 9. Authorized Sandbox functional testing | blocked | Credentials, independent authorization and bridge configuration required. Follow [checklist](docs/abdm/SANDBOX-CHECKLIST.md) and record witnessed results separately |
| 10. Production enablement | pending | Obtain applicable security and exit approvals, rehearse rollback, verify tenant controls and obtain explicit release approval |

Project progress is independent of NHA milestone scores. Stop after the local Stage 8 work for owner review. For each later step record dated evidence against the exact revision. Never put credentials, raw callbacks, patient details, OTPs or identifiable screenshots in Git.

## How to repeat the review

Open a new Codex session in this repository. Invoke `$hms-abdm-provider-review` for a specified revision and milestone, or `$hms-abdm-regression-check` for a change review. Both use the installed NHA plugin when available. They do not install it or configure MCP. See the [case index](docs/abdm/CASES.csv) for the snapshot scope. Existing exit checklists and source comments are historical leads only.
