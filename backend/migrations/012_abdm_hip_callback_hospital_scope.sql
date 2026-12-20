BEGIN;

-- Resolve a verified gateway callback before a hospital context has been set.
-- All subsequent clinical reads and writes use the ordinary tenant policies.
DROP POLICY IF EXISTS hip_callback_hospital_lookup ON public.hospitals;
CREATE POLICY hip_callback_hospital_lookup ON public.hospitals FOR SELECT
    USING (
        public.hms_current_hospital_id() IS NULL
        AND is_active AND NOT is_deleted
        AND hip_id = NULLIF(current_setting('app.abdm_callback_hip_id', true), '')
        AND abdm_env IN ('SANDBOX', 'PRODUCTION')
        AND abdm_env = current_setting('app.abdm_callback_mode', true)
    );

COMMIT;
