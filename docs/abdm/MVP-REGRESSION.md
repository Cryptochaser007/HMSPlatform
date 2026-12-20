# Stage 2 · Local clinical regression baseline

**14 December 2026 IST · Reviewed.** The working tree included the pending EMR, access, PDF and billing work on top of `5794a2dea73a96d3554678c5758d6564f1bf6498`. Checking out that commit alone will omit some tested files. No changes were staged or released. Keep ABDM disabled for the MVP.

The results below describe the Stage 2 snapshot. The [Stage 3 runner](STAGE3-LOCAL.md) also replays migration 013 and adds an offline gateway test selection.

## Results

| Check | Local evidence |
| --- | --- |
| API and database | 129 passed in 95.35 seconds, 0 skipped. Initial suite had 128 passes. The added two-hospital journey caught a signing retry bug before the fix. |
| Frontend | 13 passed, 0 skipped. React rendered navigation and billing access for nine roles. Four form tests invoked submit handlers with a stubbed session check and billing API. |
| Static and build | Ruff passed. Configured mypy found no issues in 128 files and printed two notes about untyped test functions. TypeScript no-emit and Vite build passed, 1,663 modules transformed. |
| Database rehearsal | Created a synthetic pre-010 database, dumped and restored it into a second database, applied 010, 011 and 012 twice, then restored the original dump independently for rollback. A legacy Fernet field remained byte-identical. Checked restricted role visibility, selected grants and callback policies, and absence of candidate columns after restore. |

## Changes and regression coverage

- A repeated signing request previously returned the original success even if the submitted care plan changed. [Consultation completion](../../backend/app/services/clinical_service.py) now derives the note ID from the encounter and a digest of the validated request including its request ID. Identical retries succeed, including reordered JSON keys. A changed plan, medication quantity or request ID returns 409. Existing signed notes are untouched. A pre-upgrade signing retry cannot prove a payload match and returns a conflict. Reload the signed record before considering an amendment.
- [Billing](../../frontend/src/pages/Billing.tsx) rechecks the signed-in user, hospital and role through the existing session verifier before invoice actions, UPI settings, consultation rates and service tariffs. Server authorization remains authoritative. [Component checks](../../frontend/tests/mvp-access.test.cjs) exercise both verification outcomes, hospital-admin account switching visibility, super-admin matrix visibility, billing availability and the disabled ABHA creation command.
- The [two-hospital journey](../../backend/tests/test_mvp_regression.py) uses real mounted routes, cookie sessions, separate accounts, identical synthetic demographics and shared retry keys. It checks doctor assignment, admin signing denial, prescription PDF retrieval, separate tariff amounts, one charge, one receipt, zero balance and sign-out. Foreign consultation, PDF, ledger and collection requests were refused. The journey asserts zero gateway calls.
- The wider suite covers patient registration and search, slots and check-in, clinical order rollback, pharmacy inventory, ward and IPD workflows, payment retries and refunds, PDF layout, and disabled ABDM routes including both callback prefixes. Existing provider tests include stubbed routing, HIP consent and linking, and synthetic prescription exports. Some tests deliberately simulate enabled integration. See the [Stage 1 audit](VERIFICATION.md) for remaining M1–M4 work.

## Repeat locally

Use Python 3.12 with the project and test dependencies, local Docker with cached `postgres:17-alpine` and `redis:7-alpine`, and installed frontend dependencies. Tested with Node 24. Run from the repository root in PowerShell. Substitute the Python executable path if necessary.

```powershell
& {
    $python = '.\.venv-stage2\Scripts\python.exe'
    & $python -B scripts/run_mvp_regression.py
    if ($LASTEXITCODE) { throw 'Regression failed' }
    & $python -B -m ruff check backend scripts/run_mvp_regression.py --no-cache
    if ($LASTEXITCODE) { throw 'Ruff failed' }
    & $python -B -m mypy backend scripts/run_mvp_regression.py --cache-dir=nul
    if ($LASTEXITCODE) { throw 'Type checking failed' }
    node frontend/tests/mvp-access.test.cjs
    if ($LASTEXITCODE) { throw 'Frontend checks failed' }
    Push-Location frontend
    try {
        .\node_modules\.bin\tsc.cmd --noEmit
        if ($LASTEXITCODE) { throw 'TypeScript failed' }
        $out = Join-Path $env:TEMP ('hms-mvp-build-' + [guid]::NewGuid().ToString('N'))
        npm.cmd run build -- --outDir $out
        if ($LASTEXITCODE) { throw 'Build failed' }
    } finally { Pop-Location }
}
```

For a shorter rehearsal append `--journey` to the Python runner command. The [runner](../../scripts/run_mvp_regression.py) uses temporary synthetic keys, random loopback ports, a source copy without environment files, a Python network guard and dedicated Docker containers. It rejects skipped tests and cleans up its containers on exit. Normal application traffic uses restricted `hms_runtime`. Owner connections are for fixture setup and verification. The [link confirmation test](../../backend/tests/test_m2_link_confirmation.py) accepts the generated owner password for a separate disposable database. Never substitute a shared database or Redis.

## Review boundaries

Component tests use server-rendered markup and stubbed handlers. Browser navigation, real cross-tab cookie changes and visual PDF review remain separate checks. The migration exercise used synthetic PostgreSQL data. A target-specific backup, restore check and rollback plan are still required before a hosted migration. No Pilot, Production, Sandbox, live gateway or remote validator was used. No formal NHA test case was completed. Stage 3 remains pending.

### Local file identifiers

SHA-256 prefixes of the six implementation and test files at review time, including pre-existing work in the two application files.

| File | Prefix |
| --- | --- |
| backend/app/services/clinical_service.py | 35d617c8bd82 |
| frontend/src/pages/Billing.tsx | 82db835b232b |
| scripts/run_mvp_regression.py | 4c8273f38347 |
| backend/tests/test_mvp_regression.py | 32685f53d6a2 |
| backend/tests/test_m2_link_confirmation.py | 204ab20625ad |
| frontend/tests/mvp-access.test.cjs | 3f8b07f09c80 |
