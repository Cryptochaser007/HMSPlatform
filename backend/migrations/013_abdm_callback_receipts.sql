-- Local Stage 3 rehearsal. A receipt commits with the clinical callback transaction.
BEGIN;
DROP POLICY IF EXISTS hiu_callback_hospital_lookup ON public.hospitals;
CREATE POLICY hiu_callback_hospital_lookup ON public.hospitals FOR SELECT
    USING (public.hms_current_hospital_id() IS NULL AND is_active AND NOT is_deleted
           AND hiu_id = NULLIF(current_setting('app.abdm_callback_hiu_id', true), '')
           AND abdm_env IN ('SANDBOX','PRODUCTION')
           AND abdm_env = current_setting('app.abdm_callback_mode', true));

CREATE TABLE IF NOT EXISTS public.abdm_callback_receipts (
    hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    mode text NOT NULL CHECK (mode IN ('SANDBOX','PRODUCTION')),
    operation text NOT NULL,
    request_hash text NOT NULL CHECK (length(request_hash) = 64),
    body_hash text NOT NULL CHECK (length(body_hash) = 64),
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (hospital_id, mode, operation, request_hash)
);
ALTER TABLE public.abdm_callback_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.abdm_callback_receipts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS callback_receipt_scope ON public.abdm_callback_receipts;
CREATE POLICY callback_receipt_scope ON public.abdm_callback_receipts
    USING (hospital_id = public.hms_current_hospital_id())
    WITH CHECK (hospital_id = public.hms_current_hospital_id());
REVOKE ALL ON public.abdm_callback_receipts FROM PUBLIC, anon, authenticated;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
        REVOKE ALL ON public.abdm_callback_receipts FROM hms_runtime;
        GRANT SELECT, INSERT ON public.abdm_callback_receipts TO hms_runtime;
    END IF;
END $$;
COMMIT;
