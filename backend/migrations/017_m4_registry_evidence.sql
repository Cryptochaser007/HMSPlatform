-- Older installations may have registry tables from the optional modules migration.
-- Do not relabel legacy records or infer provenance from a previous status string.
BEGIN;
CREATE TABLE IF NOT EXISTS public.hfr_facilities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    hfr_id varchar(100) UNIQUE, facility_name varchar(255) NOT NULL, facility_type varchar(100),
    bridge_code varchar(100), address jsonb NOT NULL DEFAULT '{}', registry_status varchar(40) NOT NULL DEFAULT 'PENDING',
    synced_at timestamptz, source_payload jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    is_deleted boolean NOT NULL DEFAULT false
);
CREATE TABLE IF NOT EXISTS public.hpr_practitioners (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    hpr_id varchar(100) UNIQUE, user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    practitioner_name varchar(255) NOT NULL, registration_number varchar(100), bridge_code varchar(100),
    specialties jsonb NOT NULL DEFAULT '[]', registry_status varchar(40) NOT NULL DEFAULT 'PENDING',
    synced_at timestamptz, source_payload jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    is_deleted boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS m4_professional_owner ON public.hpr_practitioners(hospital_id,user_id);
CREATE TABLE IF NOT EXISTS public.abdm_registry_links (
    hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    mode text NOT NULL CHECK(mode IN ('SANDBOX','PRODUCTION')),
    facility_id text NOT NULL, bridge_id text NOT NULL, service_type text NOT NULL CHECK(service_type IN ('HIP','HIU')),
    service_id text NOT NULL, active boolean NOT NULL DEFAULT false, checked_at timestamptz NOT NULL,
    PRIMARY KEY(hospital_id,mode,service_type),
    UNIQUE(mode,service_type,service_id)
);
CREATE TABLE IF NOT EXISTS public.abdm_registry_drafts (
    id uuid PRIMARY KEY, hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
    mode text NOT NULL CHECK(mode IN ('SANDBOX','PRODUCTION')), actor_id uuid NOT NULL REFERENCES public.users(id),
    kind text NOT NULL CHECK(kind IN ('HFR','HPR')), subject_id uuid NOT NULL,
    operation text NOT NULL CHECK(operation IN ('CREATE','UPDATE')),
    bridge_id text NOT NULL, facility_id text NOT NULL, version integer NOT NULL DEFAULT 1 CHECK(version > 0),
    encrypted_form text, tracking_id text, updated_at timestamptz NOT NULL DEFAULT now(),
    state text NOT NULL CHECK(state IN ('DRAFT','SUBMITTED','REJECTED','APPROVED')),
    UNIQUE(hospital_id, mode, kind, tracking_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS m4_one_open_registration ON public.abdm_registry_drafts
    (hospital_id, mode, kind, subject_id) WHERE state IN ('DRAFT','SUBMITTED');
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['hfr_facilities','hpr_practitioners','abdm_registry_links','abdm_registry_drafts'] LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',t);
    EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',t);
    EXECUTE format('DROP POLICY IF EXISTS m4_tenant ON public.%I',t);
    EXECUTE format('DROP POLICY IF EXISTS m4_boundary ON public.%I',t);
    EXECUTE format('CREATE POLICY m4_tenant ON public.%I USING (hospital_id=public.hms_current_hospital_id()) WITH CHECK (hospital_id=public.hms_current_hospital_id())',t);
    EXECUTE format('CREATE POLICY m4_boundary ON public.%I AS RESTRICTIVE USING (hospital_id=public.hms_current_hospital_id()) WITH CHECK (hospital_id=public.hms_current_hospital_id())',t);
    EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated',t);
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
      EXECUTE format('REVOKE ALL ON public.%I FROM hms_runtime',t);
      EXECUTE format('GRANT SELECT,INSERT,UPDATE ON public.%I TO hms_runtime',t);
    END IF;
  END LOOP;
END $$;
COMMIT;
