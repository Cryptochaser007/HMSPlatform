-- Do not rewrite or merge existing records. Duplicate legacy identifiers abort this transaction.
BEGIN;
CREATE UNIQUE INDEX IF NOT EXISTS uq_m1_patient_number
    ON public.patients (hospital_id, (replace(btrim(abha_id), '-', '')))
    WHERE nullif(btrim(abha_id), '') IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_m1_patient_address
    ON public.patients (hospital_id, (lower(btrim(abha_address))))
    WHERE nullif(btrim(abha_address), '') IS NOT NULL;
ALTER TABLE public.patients DROP CONSTRAINT IF EXISTS patients_abha_id_key;

-- Old shares have no trustworthy origin and must be scanned again for registration.
ALTER TABLE public.abdm_share_profiles ADD COLUMN IF NOT EXISTS source_mode text
    CHECK (source_mode IN ('SANDBOX','PRODUCTION'));
ALTER TABLE public.abdm_share_profiles ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz;
CREATE UNIQUE INDEX IF NOT EXISTS uq_m1_hospital_share
    ON public.abdm_share_profiles (hospital_id, source_mode, request_id);
ALTER TABLE public.abdm_share_profiles DROP CONSTRAINT IF EXISTS abdm_share_profiles_request_id_key;
COMMIT;
