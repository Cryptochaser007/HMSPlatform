-- Patient-initiated linking. No OTP, contact or ABHA in clear text.
BEGIN;
CREATE TABLE IF NOT EXISTS public.abdm_link_sessions (
    hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    mode text NOT NULL CHECK (mode IN ('SANDBOX','PRODUCTION')),
    hip_id text NOT NULL,
    transaction_id text NOT NULL,
    patient_id uuid NOT NULL REFERENCES public.patients(id),
    link_ref uuid UNIQUE,
    evidence text,
    attempts smallint NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    state text NOT NULL CHECK (state IN ('DISCOVERED','CHALLENGED','CONFIRMED','LOCKED')),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY(hospital_id, mode, hip_id, transaction_id)
);
ALTER TABLE public.abdm_link_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.abdm_link_sessions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS m2_link_session_scope ON public.abdm_link_sessions;
CREATE POLICY m2_link_session_scope ON public.abdm_link_sessions
    USING (hospital_id = public.hms_current_hospital_id())
    WITH CHECK (hospital_id = public.hms_current_hospital_id());
REVOKE ALL ON public.abdm_link_sessions FROM PUBLIC, anon, authenticated;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
        REVOKE ALL ON public.abdm_link_sessions FROM hms_runtime;
        GRANT SELECT, INSERT, UPDATE ON public.abdm_link_sessions TO hms_runtime;
    END IF;
END $$;
COMMIT;
