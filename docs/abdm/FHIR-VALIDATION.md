# FHIR evidence and remaining checks

**15 December 2026.** [Stage 5 evidence](STAGE5-LOCAL.md) covers the latest local prescription, consultation and discharge documents. It distinguishes checks using NRCeS 6.5.0 profile snapshots from a full validator run. The table below is the earlier committed baseline.

Scope is the committed clinical export path at 5794a2d. The NHA `abdm-fhir` audit guidance calls for representative application output. No real records were used. [NRCeS implementation guide](https://www.nrces.in/ndhm/fhir/r4/) and package `ndhm.in#6.5.0` are the project reference for the prior prescription check. Confirm the target package at formal testing.

| Record | Evidence | Remaining verification |
| --- | --- | --- |
| PrescriptionRecord | [Stored orders](../../backend/app/abdm/hip_service.py#L987) require identifiers, include actual prescriber, SNOMED code when present, timing and narrative. [Tests](../../backend/tests/test_abdm_prescription_export.py) cover differing clinicians, missing identifiers, references and encrypted selection | Prior synthetic validation reported zero errors and warnings. This review did not rerun the profile validator. Recheck on the final build including quantity, route, dose and substitutions. Quantity is not passed at the reviewed MedicationRequest call site |
| OPConsultRecord | [Stored encounter](../../backend/app/abdm/hip_service.py#L1036) builds conditions from coded assessments and includes medication requests | Compare signed SOAP, vitals, diagnosis, clinician, medication and specimen dates. Confirm finalized-note handling and missing codes. Validate complete references and narratives |
| DiagnosticReportRecord | [Helper](../../backend/app/utils/fhir.py#L663) and MOCK examples. [Live encounter dispatcher](../../backend/app/abdm/hip_service.py#L895) permits OPConsultation and Prescription only | Connect verified laboratory and radiology results with source identifiers, interpretation, units, terminology and correct patient. Test partial and mixed-type requests. An unsupported type currently rejects the set |
| DischargeSummaryRecord | [IPD discharge](../../backend/app/services/ipd_abdm.py#L50) uses a separate discharge reference, reads hospital-scoped data and checks consent and linked context | Validate the decrypted finalized summary, dates, references, discharge clinician and medications. Test single-reference limitation and mixed requests |
| Other types | No equivalent stored export established for immunization, wellness, invoices or generic documents | Determine applicability from the actual deployment scope. Do not advertise a type merely because the viewer can parse it |

## Reproducible exit criteria

1. Save only disposable synthetic application output from both hospitals. Include a second prescriber, an incomplete record and a request outside the granted interval. Never upload records to an external validator.
2. Check document type, Composition first, mandatory sections, unique entry URLs, typed references, patient, organization and practitioner resolution, clinical accuracy, codes, escaped narratives and absence of placeholders. Reject missing data without substitutions.
3. Run the pinned offline R4 validator with its dependency and terminology versions recorded. Retain sanitized counts per profile, warnings with disposition, revision and tool version. Repeat after any EMR change.
4. Exercise actual encrypted handoff against independently produced fixtures, including tampered input, multiple entries, replay and incompatible keys. Confirm matching consent and document scope after decryption. A same-library round trip only demonstrates internal consistency.
