-- HIU state is independent of HIP consent rows, including for a hospital in both roles.
BEGIN;
CREATE TABLE IF NOT EXISTS public.abdm_hiu_requests (
    id uuid PRIMARY KEY, hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    mode text NOT NULL CHECK (mode IN ('SANDBOX','PRODUCTION')), hiu_id text NOT NULL,
    encounter_id uuid NOT NULL REFERENCES public.encounters(id),
    patient_id uuid NOT NULL REFERENCES public.patients(id), doctor_id uuid NOT NULL REFERENCES public.users(id),
    gateway_id text, status_id text, identity_cipher text, hi_types jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), date_from timestamptz NOT NULL,
    date_to timestamptz NOT NULL, erase_at timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('PENDING','REQUESTED','NOTIFIED','DENIED','REVOKED','EXPIRED','FAILED')),
    CHECK (date_from < date_to AND date_to < erase_at),
    UNIQUE (hospital_id,id), UNIQUE(hospital_id,mode,hiu_id,gateway_id)
);
CREATE INDEX IF NOT EXISTS hiu_viewer ON public.abdm_hiu_requests(hospital_id,doctor_id,encounter_id,created_at);
CREATE TABLE IF NOT EXISTS public.abdm_hiu_grants (
    hospital_id uuid NOT NULL, request_id uuid NOT NULL, consent_id text NOT NULL,
    fetch_id text NOT NULL UNIQUE, hip_id text, signed_cipher text, erase_at timestamptz NOT NULL,
    state text NOT NULL CHECK (state IN ('PENDING','GRANTED','DENIED','REVOKED','EXPIRED','FAILED')),
    exchange_id text UNIQUE, txn text, key_cipher text, key_expiry timestamptz,
    page_count integer CHECK (page_count BETWEEN 1 AND 100), received_at timestamptz,
    PRIMARY KEY (hospital_id,consent_id), UNIQUE(hospital_id,txn),
    FOREIGN KEY(hospital_id, request_id) REFERENCES public.abdm_hiu_requests(hospital_id,id)
);
CREATE INDEX IF NOT EXISTS hiu_request_grants ON public.abdm_hiu_grants(hospital_id,request_id);
CREATE INDEX IF NOT EXISTS hiu_retention ON public.abdm_hiu_grants(hospital_id,erase_at);
CREATE TABLE IF NOT EXISTS public.abdm_hiu_pages (
    hospital_id uuid NOT NULL, consent_id text NOT NULL, page_no integer NOT NULL CHECK(page_no BETWEEN 0 AND 99),
    digest text NOT NULL, document_hash text NOT NULL, record_cipher text,
    PRIMARY KEY (hospital_id,consent_id,page_no), UNIQUE(hospital_id,consent_id,document_hash),
    FOREIGN KEY(hospital_id,consent_id) REFERENCES public.abdm_hiu_grants(hospital_id,consent_id)
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['abdm_hiu_requests','abdm_hiu_grants','abdm_hiu_pages'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS hiu_scope ON public.%I',t);
        EXECUTE format('CREATE POLICY hiu_scope ON public.%I USING (hospital_id=public.hms_current_hospital_id()) WITH CHECK (hospital_id=public.hms_current_hospital_id())',t);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated',t);
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
            EXECUTE format('REVOKE ALL ON public.%I FROM hms_runtime',t);
            EXECUTE format('GRANT SELECT, INSERT, UPDATE ON public.%I TO hms_runtime',t);
        END IF;
    END LOOP;
END $$;
COMMIT;
