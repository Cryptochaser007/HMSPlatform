# OPD consultation stationery · J.1 and J.2

Base b4d147b. Print from checked-in, in-progress or completed OPD visits. A reprint uses current hospital branding and demographics. Each request audits PDF generation, not physical printer completion. There is no card for an appointment awaiting check-in. Billing requires a matching patient and visit. Front Desk, Hospital Admin and Billing Clerk receive blank observation lines. Only the assigned doctor can receive vitals from the latest finalized note with vitals on that encounter.

## Provider impact

M1 uses existing local patient identity only. No ABHA, mobile, Aadhaar or linkage is printed. M2 and FHIR export continue to use committed clinical records. This sheet creates no medication, digital signature, signed record, visit or claim. M3 sharing and M4 registration are untouched. Offline testing does not constitute NHA approval. Keep exchange disabled. Use controlled printers and hand the sheet to the confirmed patient.

## Checks

Run scripts/run_mvp_regression.py in isolation and frontend/tests/queue-doctor.browser.cjs against built assets. Inspect both paper sizes with synthetic data. Check cross-hospital denial, non-assigned doctor denial, no-store, unauthenticated requests, and stable billing on reprint. Confirm printer margins at actual size before rollout. The current PDF fonts have limited script coverage. Handwritten sheets require a separate clinical documentation process.
