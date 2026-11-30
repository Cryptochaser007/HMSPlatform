BEGIN;

CREATE UNIQUE INDEX IF NOT EXISTS users_hospital_account_key ON public.users (hospital_id, id);

CREATE TABLE IF NOT EXISTS public.staff_directory (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    category text NOT NULL CHECK (category IN ('DOCTOR','NURSE','WARD_ATTENDANT','HOUSEKEEPING',
        'PHARMACIST','LAB_TECHNICIAN','RADIOLOGIST','BILLING_CLERK','FRONT_DESK','OTHER')),
    staff_code varchar(64) NOT NULL CHECK (btrim(staff_code) <> '' AND staff_code = btrim(staff_code)),
    user_id uuid UNIQUE,
    full_name varchar(255),
    department varchar(100),
    FOREIGN KEY (hospital_id, user_id) REFERENCES public.users(hospital_id, id),
    CHECK ((user_id IS NULL AND full_name IS NOT NULL AND category <> 'DOCTOR') OR
           (user_id = id AND user_id IS NOT NULL AND full_name IS NULL AND department IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS staff_directory_code_key
    ON public.staff_directory (hospital_id, category, lower(staff_code));

ALTER TABLE public.staff_directory ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.staff_directory FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS staff_directory_tenant ON public.staff_directory;
CREATE POLICY staff_directory_tenant ON public.staff_directory
    USING (hospital_id = public.hms_current_hospital_id())
    WITH CHECK (hospital_id = public.hms_current_hospital_id());

REVOKE ALL ON public.staff_directory FROM PUBLIC;
DO $$
DECLARE api_role text;
BEGIN
    FOREACH api_role IN ARRAY ARRAY['anon','authenticated'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = api_role) THEN
            EXECUTE format('REVOKE ALL ON public.staff_directory FROM %I', api_role);
        END IF;
    END LOOP;
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hms_runtime') THEN
        GRANT SELECT, INSERT, UPDATE ON public.staff_directory TO hms_runtime;
    END IF;
END $$;
COMMIT;
