# OPD consultation stationery · J.1 and J.2

Base b4d147b. Print from checked-in, in-progress or completed OPD visits. A reprint uses current hospital branding and demographics. Each request audits PDF generation, not physical printer completion. There is no card for an appointment awaiting check-in. Billing requires a matching patient and visit. Front Desk, Hospital Admin and Billing Clerk receive blank observation lines. Only the assigned doctor can receive vitals from the latest finalized note with vitals on that encounter.

## Provider impact

M1 uses existing local patient identity only. No ABHA, mobile, Aadhaar or linkage is printed. M2 and FHIR export continue to use committed clinical records. This sheet creates no medication, digital signature, signed record, visit or claim. M3 sharing and M4 registration are untouched. Offline testing does not constitute NHA approval. Keep exchange disabled. Use controlled printers and hand the sheet to the confirmed patient.

## Checks

Run scripts/run_mvp_regression.py in isolation and frontend/tests/queue-doctor.browser.cjs against built assets. Inspect both paper sizes with synthetic data. Check cross-hospital denial, non-assigned doctor denial, no-store, unauthenticated requests, and stable billing on reprint. Confirm printer margins at actual size before rollout. The current PDF fonts have limited script coverage. Handwritten sheets require a separate clinical documentation process.

## J.3 - Patient Registry counter check-in

Hospital Admin and Front Desk can select a patient after mobile search or continue from registration. Confirm name, DOB and UHID for shared numbers. The counter queries today's OPD encounters in IST. Existing bookings use appointment check-in, existing checked-in visits use the print endpoint and walk-ins lock the patient row before checking for a same-doctor visit. The guard applies to counter walk-ins only. Ordinary queue entry remains available for exceptions. No new phone storage, ABHA verification, billing, care context, signature or FHIR export is introduced. The existing registration consent and tenant checks still apply.

Local evidence includes the 219-test offline suite, six focused journeys including a two-account race, and intercepted Chrome tests for shared numbers, print failure, booking and mobile prefill. These checks do not establish live ABDM compliance. Pilot verification is pending. Confirm actual paper output, the consultation timeline and billing stability before rollout.

## J.3A - Name and optional mobile

Mobile is optional only with explicit confirmation on new registrations. A missing mobile stays null, with no phone lookup hash or mobile notifications. An existing mobile cannot be erased through registration edits. Add one later using Edit patient. The registry checks for possible same-name records in the current hospital before saving a no-mobile patient. Operators must check date of birth and UHID. Name matches are advisory, not identity verification or an automatic merge. Variations in spelling can still miss a match.

M1 registration remains local, with no new ABHA link. No substitute OTP destination is introduced for M2. M3, M4 and FHIR generation are unchanged. Test registration, same-name and shared-number selection, concurrent check-in, notification rejection, cross-tenant access, print and reprint on synthetic fixtures. Migration 026 preserves existing encrypted values and RLS. Once null phones exist, rollback must retain nullable patient readers. Do not restore NOT NULL with placeholder numbers.
