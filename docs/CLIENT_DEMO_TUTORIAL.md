# Synthetic Demo Hospital · ten-minute walkthrough

Use [OCI Pilot](https://hms-demo-pilot.duckdns.org/login) from an approved network. Confirm the hospital, role and synthetic UHID at every handoff. Use a different browser profile per role. Never enter real health information, scan a payment code or send a prescription. This is a rehearsal.

## Sign-in cards

The host privately supplies each tester's full synthetic email and individual password. The names below identify the accounts for the host. Old shared demo logins are disabled. Do not distribute the administrator role.

| Persona | Sign-in option | Login name | First screen to open |
| --- | --- | --- | --- |
| Front desk | Staff | desk | Patients |
| Doctor | Doctor | sharma, priya or verma | Doctor Console |
| Nurse | Staff | nurse | Nursing Console → OPD vitals |
| Laboratory | Staff | lab | Laboratory |
| Pharmacy | Staff | pharmacy | Pharmacy |
| Billing | Staff | billing | Billing |
| Host | Hospital administrator | admin | Hospital Command Center |

## Timed demonstration

**0–2 minutes · Front desk.** Search for Synthetic Walkin. Open View Details, show the UHID, then return. For a new patient choose Register Patient, use fictitious values, verify the calculated age and confirm the privacy notice. Skip ABHA, optional demographics and photo. Save once and note the UHID.

**2–3 minutes · Booking.** Open Appointments & Visits → Book Appointment. Select the same UHID, General Medicine, Synthetic Sharma and an available time today. Review the ₹500 consultation tariff. Choose Pay later, book once and return to the list. Point out the appointment and payment badges. Check in once and find the token in OPD Queue. A later date allows booking only. If needed, use a different synthetic walk-in and issue a token instead.

**3–4 minutes · Nurse.** Open OPD vitals. Verify the token and doctor. Enter synthetic height 170 cm, weight 65 kg and pulse 72. Expect BMI 22.5. Enter a synthetic observation and hand over once. Return to the nurse queue to show the saved state.

**4–6 minutes · Doctor.** Refresh Doctor Console, locate the same patient and open the visit. Verify the handover, history and time. Start or resume, enter a synthetic SOAP note and test ICD code. Search the catalogue for paracetamol, point out stock and terminology, and demonstrate frequency and timing shortcuts. Review allergies and the preview. Add a synthetic lab or imaging order. Sign only the test encounter, open the PDF and verify UHID, quantity and timing.

**6–7 minutes · Lab and pharmacy.** Show the investigation order from the consultation and the laboratory catalogue where permitted. Show Pharmacy inventory and batch availability. Explain the difference between prescribing and dispensing. The laboratory and radiology portal screens are limited. Do not promise a complete result workstation.

**7–8 minutes · Inpatient care.** Use a separate active walk-in for Synthetic Ward. From IPD Command Center choose an available General bed and the correct active encounter. Show the bed inspector, ICU destination cost and estimated versus posted charges. A confirmed transfer starts housekeeping. Do not transfer an unrelated patient or close an active ledger to illustrate the screen.

**8–9 minutes · Billing.** Find the original outpatient UHID. Verify one consultation and any ordered services before payment. Show issue and visit dates. For a synthetic cash payment use the displayed balance only. Submit once and wait for the receipt. Check Paid, ₹0 due and download the invoice. Use a previously paid synthetic invoice if the price needs review.

**9–10 minutes · Admin.** Show role-specific workspaces and OPD waiting indicators. Use the readiness report for audit and quality evidence. A finalized record has a timestamp and integrity digest. Sensitive fields use AES-256-GCM. Live ABDM exchange is off pending Sandbox testing. The demo does not establish accreditation or successful external exchange.

Sign out of every browser profile. Close PDFs and remove local test downloads after review.
