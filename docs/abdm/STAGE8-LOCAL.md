# Stage 8 · Frozen local release candidate

**15 December 2026 IST · Candidate `125f5d3a201b` passed local regression and awaits review.** Keep live ABDM disabled. The review covers the application snapshot and the compiled frontend. It grants no deployment, data migration or Sandbox approval.

## What is frozen

The base commit is `5794a2dea73a96d3554678c5758d6564f1bf6498`. At capture the local checkout had 67 modified and 48 untracked files. The snapshot includes pending backend and frontend code, tests, SQL migrations, regression tools, the sample medicine catalogue, dependency declarations, frontend lockfile and case inventory. Checking out the base commit alone would miss the reviewed work.

The candidate ID is the first 12 characters of the SHA-256 digest of the sorted per-file manifest. The local folder `build/hms-rc-125f5d3a201b/` is Git-ignored. Keep it private. No settings files for the hosted environments, local environment files, installed packages, database exports or credentials from the environment were needed. The application archive includes test fixtures and development scripts. Do not serve it publicly.

| Local file | SHA-256 |
| --- | --- |
| `SHA256SUMS` · 228 paths | `125f5d3a201be882c98b119874375f0afab8a3847a761bf801b27ff8e465d019` |
| `source.zip` | `3a358b8876e42ace87f9f6cc0e7eea30236a6259d1710609c71fc545cf501f49` |
| `frontend-dist.zip` | `2f1041c882c44d2c1cc1668842e181f987b8b87031469970b05ee3134559b119` |

Each run extracted a fresh copy and checked every source file before and after execution. The working files also matched the frozen manifest. This freeze uses file hashes and local archives. Git HEAD, tags and the index are unchanged. Rebuild and repeat the checks if candidate inputs change.

## Regression evidence

| Check | Outcome on this candidate |
| --- | --- |
| [Full backend suite](../../scripts/run_mvp_regression.py) | Python 3.12.13, pytest 8.3.0, 169 passed in 165.20 seconds, zero failures and zero skips. No test selection flags. Used the SHA-256 pinned local NRCeS 6.5.0 package. |
| Database | Disposable PostgreSQL 17 and Redis 7 on loopback. Applied migrations 010–017 twice, tested restricted role visibility and grants, verified an unchanged encrypted canary and restored a synthetic pre-010 backup independently. No hosted data or optional legacy registry upgrade was tested. |
| Clinical continuity | [Two hospitals](../../backend/tests/test_mvp_regression.py) exercised sign-in, patient and visit creation, signing retries, prescription PDF, single billing and receipt, payment, foreign access denial and sign-out with gateway calls blocked. The broader suite covered appointments, pharmacy, IPD, staff, encryption and disabled ABDM actions. |
| Provider journeys | [M1](STAGE4-LOCAL.md) identity, [M2](STAGE5-LOCAL.md) linking and consent, [M3](STAGE6-LOCAL.md) retrieval and expiry, [M4](STAGE7-LOCAL.md) professional and facility verification. Synthetic gateway, peer and registry responses only. Python network guard restricted test connections to loopback. Earlier isolated unit tests use stubs as documented in the individual reports. |
| Static checks | Ruff 0.17.6 passed. Mypy 2.4.1 reported zero errors in 145 files and two existing notes about untyped test bodies. Scope was backend plus the regression runner. Git whitespace check passed. |
| Dependencies | All 22 backend declarations satisfied. Offline uv compatibility check passed for 78 installed packages. All 16 direct frontend dependencies matched the lockfile. No clean installation or online vulnerability scan. |
| [Frontend tests](../../frontend/tests/mvp-access.test.cjs) | Node 24.16.0, 19 passed, zero failures or skips. Component rendering and handler checks include nine roles, consent, identity and billing. No interactive browser session. |
| Build | TypeScript no-emit and offline npm build passed. Vite 5.4.21 transformed 1,664 modules. The archive contains 13 files. All 12 referenced JS and CSS assets resolved. |

## Review boundary

The frozen [inventory](CASES.csv) matches the installed NHA integrators assistant 0.11.1 catalogue dated 2026-09-16 for the assumed private-provider track. Compared every ID and private marking against the 17 M1 functionality files and the M2–M4 matrices. All report anchors resolved. The 319 entries comprise 100 M1, 13 M2, 16 M3 and 190 M4 entries. They include 155 mandatory, 14 conditional, 139 optional, 10 inapplicable and one unnumbered entry. The six suffixed bridge IDs are distinct. All formal results remain unrun.

Before enabling exchange, confirm the latest authorized workbook, [gateway trust and signatures](STAGE3-LOCAL.md), real provider linkage, OTP handling, document uploads, delivery retry and retention operations. The pinned [FHIR checks](FHIR-VALIDATION.md) exercise selected profile rules. Full independent validation, live interoperability and browser verification remain open. Credentials alone will not close these gaps.

Stop here for review. [Stage 9](SANDBOX-CHECKLIST.md) requires separate authorization.
