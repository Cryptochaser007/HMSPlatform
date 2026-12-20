# M1 · ABHA and the registration counter

**Stage 4 update, 15 December 2026.** See the [local changes, test results and remaining gaps](STAGE4-LOCAL.md). The findings below describe the original Stage 1 audit and are retained for comparison.

**Blocked for live identity use.** An incomplete profile can look verified. The HMS must still register an ordinary patient with a hospital UHID. [Case index](CASES.csv) covers 100 M1 entries on the private track. Labels below describe local evidence. No external identity was tested.

## Enrol

14 creation entries. [AbhaPortal](../../frontend/src/pages/AbhaPortal.tsx#L147) and [ABHA service](../../backend/app/abdm/abha_service.py#L83) cover consent UI, Aadhaar OTP, resend, enrolment and suggestions. [Certificate handling](../../backend/app/abdm/abha_service.py#L510) caches key text for 23 hours and selects fixed OAEP parameters. Confirm the scope-specific certificate, algorithm, encoding, expiry and rotation using current fixtures before using live values.

The UI selects an address in state. I found no matching frontend call to [finalize the chosen address](../../backend/app/abdm/abha_service.py#L876). The service also has card and QR calls. The portal's display alone does not prove the returned card is downloaded. Test rejected consent with zero outbound calls, already-enrolled and fresh users, cooldown, wrong and stale OTPs, suggestions, address conflict and an actual authorized download. For CRT_ABHA_116 demonstrate existing-patient matching before allocating another UHID. Confirm when conditional case 112 applies.

## Login

Four number/address entries. [Portal verification](../../frontend/src/pages/AbhaPortal.tsx#L300) dispatches Aadhaar or mobile operations. [Profile lookup](../../backend/app/abdm/abha_service.py#L238) passes an identifier. Address search alone cannot establish ownership. Trace both number and address through their distinct OTP scopes, selected user token and authorized profile retrieval. Test cross-transaction and expired-token refusal. No complete address-specific request, verify and profile chain was found in the reviewed UI.

## Recovery

13 mobile and Aadhaar entries. [Login helpers](../../backend/app/abdm/abha_service.py#L709) exist. The mobile test accepts the presence of an accounts field or one number. Verify zero, one and multiple accounts, explicit selection, masked choices, correct profile and cancellation without linking. Test both channels through the UI with a real staff permission boundary and synthetic responses.

## Mapping

**First fix.** [Profile parsing](../../backend/app/abdm/abha_service.py#L885) defaults missing verification evidence to verified and supplies a birth year. A local empty-profile probe returned `VERIFIED`. The [privileged link route](../../backend/app/api/v1/abdm.py#L199) passes submitted KYC state to [the writer](../../backend/app/abdm/abha_service.py#L255), which stamps verification time without matching a completed verification transaction in this method.

Require positive, current issuer evidence bound server-side to this hospital, patient, number, address and journey. Reject missing or contradictory evidence, replay, another hospital's session and conflicting patient links. Keep the UUID and local UHID stable. The [base schema](../../scripts/supabase_schema.sql#L180) and [ORM](../../backend/app/models/patient.py#L26) declare global ABHA uniqueness. Check effective indexes on a disposable migrated schema. Test duplicate prevention within one hospital and independent registration at two hospitals without disclosing another hospital's patient. No hosted schema was inspected.

## Counter

Two Scan & Share entries. The installed M1 scan-and-share guidance specifies `/api/v3/hip/patient/share` and `/api/hiecm/patient-share/v3/on-share`. [Routes](../../backend/app/abdm/callbacks.py#L170) and [configuration](../../backend/app/abdm/config.py#L86) use `/api/v3/hip/patient-share` and `/gateway/v3/hip/patient-share/on-share`. Reconcile both directions with current documentation. The handler uses the staff database session. Its [acknowledgement](../../backend/app/abdm/abha_service.py#L431) uses a body-derived ID and logs dispatch failure. Prove one counter token after retries, correct header correlation, expiry, correct hospital and single-use [autofill](../../backend/app/services/patient_registration_share.py). Simulated profile data must never populate a real registration.

## Other

66 remaining entries cover optional mobile changes, QR reading, face, biometric and driving-licence journeys, plus ten government-only entries. Keep optional journeys out of scope unless chosen. Demographic enrolment is present in [the API](../../backend/app/api/v1/abdm.py#L416) and the portal. Restrict its availability to an eligible entity before enabling M1. The local [M1 tests](../../backend/tests/test_m1_mandatory.py#L30) override staff authentication and enable simulation. Test names and the older matrix do not establish current private case coverage.
