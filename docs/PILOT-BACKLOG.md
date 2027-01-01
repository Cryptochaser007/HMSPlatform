# OCI Pilot functional testing

## J.2A - OPD consultation card clinical checklist (parked pending client feedback)

- [ ] Revisit only after client feedback on writing space, readability and workflow. Keep the existing A4 and A5 layouts unchanged for J.3.
- [ ] Consider clinician-reviewed, unchecked prompts for pain, medical history, allergies, general and systemic examination and diet. Keep A5 compact. Never infer clinical findings or create records from these prompts.
- [ ] Test physical prints with and without letterhead before rollout if requested.

## Follow-up after Phase I

- [ ] Review the IPD Command Center workflow from admission through transfers, billing clearance, discharge and bed turnover with clinical and billing staff.
- [ ] Review the discharge summary page separately, including draft review, signing, printing and reprint permissions.

## Release register · 29 Dec 2026

Production source d1fb635 matches main 8a270ba. This register supersedes old demo labels. The numbered scenarios below remain acceptance and regression references.

| Area | Delivered baseline | Remaining |
| --- | --- | --- |
| Patients and OPD (1–2, 11, E) | Details, edit and assigned doctor, nursing handover, stale queue and audited token actions | Regression coverage on every release |
| Appointments (3, 10) | Separate status labels, check-in guidance, schedule save feedback | G through G.4 released via PR #5. Weekly calendar deferred to L |
| Billing (4–7, 9) | Hospital-specific numbering and prefixes, filters, receipts, EOD, credits, refunds, outstanding filter and cancellation watermark | H and K below |
| Staff (A–D) | Account lifecycle, archival, activity history and optional cashier permissions | Role dashboard refinements in M |
| IPD (8) | Current and destination rates, estimated and posted charges, payer balances | I below |
| EMR (F through F.4) | Strength matching, picker, duplicate review and signing checks | J below |

## Remaining work in recommended order

- [x] G through G.4 released. Follow-up quotes, counts, cancellation, duplicate prevention and live OPD queue identity and actions.
- [ ] H (local implementation, Pilot review pending) · Add payer-specific Pay full, doctor filter, receipt/refund timeline, keyboard controls, queue contrast and walk-in invoicing guidance. Verify split refunds on mobile and reconcile EOD and CSV by IST payment date.
- [ ] I.1 · Implemented for Pilot review. Stay history shows captured daily/hourly rates, transfer and estimate clocks, posted and unposted GST and package lines. Regression covers five minutes at INR 500/day with INR 169.82 posted.
- [ ] I.1A · Pilot review of admission-scoped alerts, estimated outstanding, zero-due controls and closure preview.
- [ ] I.2 and I.2A · Pilot review of deposit preview, encrypted receipt snapshot, masked optional contact and A5 ADV receipts. Previously issued receipts lack the new snapshot.
- [ ] I.3 · Pilot review of posted self-pay applications, admin-recorded returns in original mode, final stay posting and EOD reconciliation. Refunds record funds already returned externally. Test with synthetic funds only.
- [ ] I.3A · Pilot review of returned-funds confirmation, active stay overrides with encrypted justification, final dues reserve and payer locks.
- [ ] I.4 · Pilot review of guided financial clearance, consolidated interim and settled PDF, and post-discharge reprint. Clinical discharge remains separate. Retain ADVANCE enum support in any rollback after applications exist. Verify bank reconciliation and correction workflows.
- [ ] J · Benchmark initial, repeated and full catalogue misses separately against 300 ms. Keep stock live.
- [ ] K · Review financial and prescription PDF spacing, patient and clinician columns, UHID, grayscale, A4/A5 and multi-page printing.
- [ ] L · Daily and weekly doctor calendars and availability navigation.
- [ ] M · Role-specific shortcuts, operational counters and empty states.
- [ ] N · Finance tooltips, payment mix labels, date consistency and chart drill-downs.
- [ ] O · Responsive layout, keyboard focus, contrast, feedback and terminology.

Keep Brevo and ABHA disabled pending separate approval. Recheck tenant isolation, offline ABDM safeguards and the current rollback target before promotion.

## 1. Patient search → View Details → Edit

**Verified on OCI Pilot**

Pilot frontend `4b5fabca3954` extended candidate `125f5d3a201b` with no backend or database changes. The previous site configuration is in `/opt/hms-pilot/rollback/patients-4b5fabca3954/nginx.conf`.

### Workflow

- Replace the row-level Edit button with **View Details**. Keep the existing visit, appointment, admission and billing shortcuts subject to their current permissions.
- Open a read-only page at `/patients/:patientId` using the selected patient's UUID. Show name and UHID prominently, followed by permitted demographics, contact details, blood group and recorded allergies. Distinguish missing information from a confirmed negative. Keep ABHA hidden while disabled.
- Show **Edit** in the page header only with `PATIENT_UPDATE`. Reuse the registration form. Cancel returns to the unchanged record. Save returns to the refreshed details for the same patient.
- **Back to results** restores the search, page and selection in memory. Keep names, UHIDs, phone numbers and search text out of URLs and persistent browser storage.

### Verification

- Local backend regression passed 170 tests, including hospital isolation and read and edit permissions for the mounted patient routes. Ruff and mypy passed.
- Local frontend passed 19 tests, TypeScript and the production build. Chrome tests with synthetic responses passed for desktop editing and narrow-screen read-only access, including keyboard selection, cancel, save, return navigation, refresh and rejected or mismatched responses.
- Pilot HTTPS served all 13 matching files, the registry and the direct detail route. Unauthenticated requests to both patient summary and registration returned HTTP 401. Health was healthy and ABDM remained disabled.
- The reviewer confirmed View Details and Edit on Pilot.

## 2. OPD Live Queue → Assigned doctor

**Verified on OCI Pilot**

The reviewer confirmed department filtering and issued a synthetic walk-in token. Release `d649e9001ac1` shows the encounter's assigned doctor above the department on desktop and mobile. A missing doctor name leaves the token visible. No migration or token reissue is required.

- Local checks passed for 171 backend tests, 19 frontend tests, Ruff, mypy, TypeScript and the build. Synthetic Chrome checks covered queue refresh, assignment mismatches, missing names and Patient Details.
- Pilot HTTPS served all 13 matching files. The signed-out encounter list returned HTTP 401. Health passed and ABDM remained disabled. Rollback files are in `/opt/hms-pilot/rollback/queue-d649e9001ac1`.
- Reviewer confirmed the doctor and department on the existing Waiting token.

## 3. Appointment booking and status clarity


- Investigate why the booking form did not show follow-up eligibility although the saved visit shows Follow up. Compare the pre-booking eligibility response with the final visit type for the same synthetic patient, doctor and date. Check loading, errors, eligibility window and paid versus free follow-ups. Add regression coverage before releasing any fix.
- Label the booking card statuses independently. Use “Appointment booked”, “Payment pending” and “Visit type · Follow-up” with distinct icons, accessible contrast and narrow-screen wrapping. Verify paid, cancelled and pending states as well. Keep billing rules unchanged.

## 4. Sequential invoice numbers


- Retain UUIDs internally and assign new invoices a human-readable number such as `INV-202612-00001`. Keep sequences independent per hospital. Preserve existing invoice numbers and links.
- Show the same number in Billing, invoice search, PDFs and related payment records. Verify concurrent issuance, retries, hospital isolation and historical lookups. Never reuse a cancelled invoice number.

## 5. Receipts and credits payment summary


- Add a **Credit adjustment** line to the invoice summary. Show ₹500 original charges, −₹100 applied credit and ₹400 adjusted total in the pilot example. Keep the refund separate and verify ₹0 due after refresh. A refund without a matching credit must leave this adjustment unchanged.

- Show gross receipts by payment method, total received, total refunded and net received under Receipts and credits. Keep individual receipts visible. Subtract refunds once, keeping invoice credits separate from money returned.
- Verify with ₹200 Cash plus ₹300 UPI. A ₹100 partial cash refund with a matching credit should show ₹500 received, ₹100 refunded, ₹400 net received and ₹0 due after refresh. Check partial payments, multiple refunds and mobile layout.

## 6. Refund form safeguards


- Show the remaining refundable amount for the selected receipt. Recalculate when the receipt changes or a refund succeeds.
- Show an inline warning when the amount exceeds that limit. Disable **Record refund** for empty, invalid, non-positive or excessive amounts.
- Verify that after ₹100 is refunded from a ₹200 Cash receipt, ₹150 is blocked before submission and ₹100 is allowed. Switching to the untouched ₹300 UPI receipt should show ₹300 available. Preserve the backend 409 check and verify rejected requests leave the ledger unchanged.

## 7. Invoice PDF layout and cancellation watermark


- Add a prominent CANCELLED watermark on every page of cancelled invoices only. Keep the printed status and show “No payment due” beside the zero balance. Verify grayscale printing, multi-page output and unobscured line items.
- Redesign the invoice with a hospital header, clear status badge, separate patient and invoice details, and distinct issue and scheduled visit dates when applicable. Align monetary columns, improve spacing and group GST, credits, payments and refunds in a readable summary with the balance due emphasized.
- Check paid, partial, pending and cancelled samples. Preserve original amounts, identifiers and ledger calculations. Verify the cancelled ₹500 OPD example shows ₹0 due.

## 8. IPD Bed Inspector and running bill


- Show the UHID prefix exactly once. Keep the selected ward, bed and patient visible when switching between Census and Billing.
- Show admission date and time, total length of stay, last transfer time (or no transfer), current stay start and elapsed billable duration. Label the time zone.
- Show the bed and nursing rates used for this stay, both daily and hourly. Distinguish unconfigured rates from explicit ₹0 and explain zero nursing charges when the reason is known. Keep editable rates separate from historical charges.
- In the inspector and billing views, distinguish posted charges, current unposted estimate, projected total and amount currently due. Show the estimate timestamp and when charges will post. Use readable charge names and show each payer's remaining balance.
- Verify ₹0.29 posted plus ₹167.78 estimated gives ₹168.07 projected and ₹0.29 due with no payments. Verify refresh, transfer and closing billing never double-count estimates.

### Transfers and ICU billing (Pilot checks 6.46–6.50)

- Before **Confirm transfer**, show the destination ward and bed, daily bed and nursing rates and combined estimated daily cost alongside the current rates. Flag missing rates and refresh the preview when the destination changes.
- Return the configured nursing rate in the hospital-scoped beds API. Pre-fill the authorized rate editor with both saved rates, preserving the difference between unset and ₹0. Label edits as applying to future stays.
- Show the rates captured at transfer in the running bill as well as the Bed Inspector, independent of permission to edit tariffs. Break down each stay by ward, bed, time interval, bed charge, nursing, GST and package adjustments.
- Add a timed regression check with a ₹500/day ICU bed, zero nursing, no GST and no package. After exactly five minutes the estimate should rise by ₹1.73–₹1.74 due to rounding. Posted charges and self-pay allocation should remain ₹169.82 with no additional lines.

## 9. Billing queue and payment controls


- Label invoice issue date and scheduled consultation date/time separately in the queue and detail panel. Show doctor and department. Rescheduling must update only the visit time.
- Improve contrast of unselected invoices. Clearly highlight the selected Pay, Charge, Discount or Payers action and provide keyboard shortcuts and visible focus. Make the active Invoices view obvious.
- Add invoice date range and doctor filters, invoice and receipt number search, a payment/refund timeline and a Pay full balance shortcut scoped to the selected payer.
- Investigate Pending invoices showing ₹0 due. Distinguish ongoing stays without posted dues from collectible balances and preserve the cancelled payer balance fix.

## 10. Appointment list and schedule feedback


- Separate doctor, department and time, use consistent dates such as 25 Dec 2026, and show outstanding amounts beside payment status. Explain when check-in becomes available.
- Add counts for total, waiting, checked-in, completed and cancelled visits, optional daily and weekly doctor calendars, and structured cancellation reasons.
- Show an accessible save confirmation after a consultation session is successfully saved. Verify error feedback and persistence after refresh.

## 11. Doctor Console visit cards and nursing handover


- Show patient name and UHID alongside the token for each visit assigned to the signed-in doctor.
- For visits with a nursing handover, show **Vitals ready** while waiting and **Vitals recorded** throughout the consultation. Use the saved handover even after the visit leaves the nursing queue.
- Display the nursing handover timestamp in IST.
- Show elapsed consultation time from the recorded start time. Refreshing or resuming must not reset the timer.
- Verify the same patient, badge and handover time after starting, refreshing and resuming a synthetic visit. Confirm visits without a nursing handover remain accessible without a misleading badge or timestamp.

## Phase E - OPD tokens across IST dates

Implemented for Pilot review on hms-cura/opd-stale-tokens. The dashboard counts checked-in OPD visits for today in IST. Admin and Front Desk can review earlier waiting entries separately. Existing encounters stay intact, including overnight consultations. The EMR avoids auto-selecting a prior-day waiting visit on open. No automatic cancellation, token reissue, billing change or migration.

ABDM impact review against 78d446e: only encounter list filtering and local presentation changed. No change to identity, consent, Gateway, M1-M4, FHIR or external exchange. Isolated regression passed 212 backend tests, 20 frontend tests and desktop/mobile queue checks. No live integration testing.

### Earlier OPD check-in management | Pilot review

- [x] Show name, UHID and age of earlier waits to Front Desk and admins. Refresh today's visible queue every 45 seconds without extending the idle session. Separate admin collection and dues cards.
- [x] After identity confirmation, choose a reason and confirm no-show, cancellation or same-visit return. Record the previous arrival and token, decision, reason and actor in the encounter audit trail. Walk-in no-shows use the closed CANCELLED encounter state with a distinct NO_SHOW audit action. Bookings also record NO_SHOW on the appointment.
- [x] Reissue a daily token on the original encounter. Keep the appointment slot history and the existing invoice. Do not reissue for new complaints or a new consultation.
- [x] Block changes for existing clinical notes or started visits. Only admins can close invoiced visits, and only for a single unpaid consultation charge without payment history. No automatic refunds or overnight closures.
- [x] Phase E reviewed, promoted and synchronised before Phase F.

## Phase F - Medicine search and prescription reliability

- Explicit labelled strengths are filtered before stock and favourite ranking. No dose conversions. Stock and clinic mode remain live. A missing match can reflect the limited catalogue candidate set.
- Show strength and form in the picker. Enter selects a highlighted result. Free text remains available via Add medicine.
- Release check on Pilot: record initial and repeated request latency separately against the 300 ms target. Verify exact labelled strengths, low and replenished stock, clinic mode, allergy check, signing and PDF. No external ABDM or email activity.

- F.1. Fit medicine suggestions above or below the input, clear the signing bar, and scroll keyboard selection into view.
- F.2. Disable repeated catalogue entries and reject duplicate IDs server-side. Require review for identical recorded ingredient and labelled strength across products. Free text and incomplete metadata need clinician review.
- F.3. Use bounded indexed prefix suggestions with live inventory. Search full catalogue restores the broader fuzzy lookup. A prefix miss also tries the broader lookup. Benchmark separately from autocomplete debounce and browser network time.

- F.3 follow-up. Filter literal prefixes after bounding indexed name and generic ranges. Measure API first lookups separately from repeat requests, fallback and browser time.
- F.4. Block incomplete prescription signing, refresh review on regimen changes, highlight matching products, allow individual removal and store an optional rationale in the encrypted signed context. Use an inline footer while editing prescriptions.
