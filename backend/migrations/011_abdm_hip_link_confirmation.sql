BEGIN;

ALTER TABLE public.abdm_care_context_links
    ADD COLUMN IF NOT EXISTS link_request_hip_id varchar(100),
    ADD COLUMN IF NOT EXISTS link_request_mode varchar(20);

-- The callback has no HMS session. Allow only a lookup for its exact outbound
-- reference, HIP and environment. Writes still require the hospital's normal RLS context.
DROP POLICY IF EXISTS hip_link_callback_lookup ON public.abdm_care_context_links;
CREATE POLICY hip_link_callback_lookup ON public.abdm_care_context_links FOR SELECT
    USING (
        public.hms_current_hospital_id() IS NULL
        AND linking_type = 'HIP_INITIATED'
        AND NOT is_deleted
        AND link_ref_number = NULLIF(current_setting('app.abdm_link_request_id', true), '')
        AND link_request_hip_id = current_setting('app.abdm_link_hip_id', true)
        AND link_request_mode = current_setting('app.abdm_link_mode', true)
    );

COMMIT;
