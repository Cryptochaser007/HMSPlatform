BEGIN;
SET LOCAL lock_timeout='3s';
CREATE TABLE IF NOT EXISTS public.ipd_advances (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    request_id uuid NOT NULL,
    received_by uuid NOT NULL,
    received_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    receipt_number varchar(40) NOT NULL,
    amount numeric(12,2) NOT NULL CHECK (amount > 0 AND amount < 100000000),
    method text NOT NULL CHECK (method IN ('CASH','UPI','CARD','NEFT')),
    depositor text NOT NULL CHECK (depositor IN ('PATIENT','RELATIVE','OTHER')),
    reference_cipher text,
    reference_hash text,
    CHECK ((method='CASH' AND reference_cipher IS NULL AND reference_hash IS NULL)
        OR (method<>'CASH' AND reference_cipher IS NOT NULL AND reference_hash IS NOT NULL)),
    PRIMARY KEY (hospital_id,request_id),
    UNIQUE (hospital_id,receipt_number),
    UNIQUE (hospital_id,method,reference_hash),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,received_by) REFERENCES public.users(hospital_id,id)
);
CREATE INDEX IF NOT EXISTS ipd_advance_history ON public.ipd_advances(hospital_id,admission_id,received_at);
ALTER TABLE public.ipd_advances ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ipd_advances FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS advance_scope ON public.ipd_advances;
CREATE POLICY advance_scope ON public.ipd_advances TO hms_runtime
    USING (hospital_id=public.hms_current_hospital_id())
    WITH CHECK (hospital_id=public.hms_current_hospital_id());
REVOKE ALL ON public.ipd_advances FROM PUBLIC,anon,authenticated,service_role,hms_runtime;
GRANT SELECT,INSERT ON public.ipd_advances TO hms_runtime;
COMMIT;
