BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.hospitals
    ADD COLUMN IF NOT EXISTS has_inhouse_pharmacy boolean NOT NULL DEFAULT false;
ALTER TABLE public.prescriptions
    ADD COLUMN IF NOT EXISTS signed_at timestamptz,
    ADD COLUMN IF NOT EXISTS clinical_context jsonb;
ALTER TABLE public.prescription_items
    ADD COLUMN IF NOT EXISTS meal_timing text[] NOT NULL DEFAULT '{}'
        CHECK (meal_timing <@ ARRAY['Before Food','After Food','With Water']
            AND NOT (meal_timing @> ARRAY['Before Food','After Food']));
CREATE INDEX IF NOT EXISTS idx_rx_signed_encounter
    ON public.prescriptions(hospital_id,encounter_id,(coalesce(signed_at,created_at)) DESC)
    WHERE status IN ('SIGNED','DISPENSED') AND NOT is_deleted;

CREATE TABLE IF NOT EXISTS public.doctor_favorite_drugs (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    doctor_id uuid NOT NULL,
    drug_id uuid NOT NULL REFERENCES public.drugs(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (hospital_id,doctor_id,drug_id),
    FOREIGN KEY (hospital_id,doctor_id) REFERENCES public.users(hospital_id,id)
);

ALTER TABLE public.doctor_favorite_drugs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.doctor_favorite_drugs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rx_own_favorites ON public.doctor_favorite_drugs;
CREATE POLICY rx_own_favorites ON public.doctor_favorite_drugs
    USING (hospital_id=public.hms_current_hospital_id()
       AND doctor_id=nullif(current_setting('app.current_user_id',true),'')::uuid)
    WITH CHECK (hospital_id=public.hms_current_hospital_id()
       AND doctor_id=nullif(current_setting('app.current_user_id',true),'')::uuid);

DROP TRIGGER IF EXISTS rx_visible_favorite_drug ON public.doctor_favorite_drugs;
CREATE TRIGGER rx_visible_favorite_drug BEFORE INSERT OR UPDATE OF drug_id,hospital_id
    ON public.doctor_favorite_drugs FOR EACH ROW EXECUTE FUNCTION public.rx_visible_drug_reference();

REVOKE ALL ON public.doctor_favorite_drugs FROM PUBLIC,anon,authenticated,service_role;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
        GRANT SELECT,INSERT,DELETE ON public.doctor_favorite_drugs TO hms_runtime;
        GRANT UPDATE (has_inhouse_pharmacy) ON public.hospitals TO hms_runtime;
    END IF;
END $$;
COMMIT;
