BEGIN;

ALTER TABLE public.users ADD COLUMN IF NOT EXISTS is_appointment_applicable boolean NOT NULL DEFAULT false;
ALTER TABLE public.departments
    ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS is_appointment_applicable boolean NOT NULL DEFAULT false;
ALTER TABLE public.hospitals
    ADD COLUMN IF NOT EXISTS appointment_followup_days integer NOT NULL DEFAULT 7 CHECK (appointment_followup_days BETWEEN 0 AND 90),
    ADD COLUMN IF NOT EXISTS appointment_free_followup boolean NOT NULL DEFAULT false;
ALTER TABLE public.patients ADD COLUMN IF NOT EXISTS secondary_number text;

-- Preserve paise-level fixed discounts when represented as a line percentage.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public'
        AND table_name='bill_items' AND column_name='discount_percent' AND numeric_scale<12) THEN
        ALTER TABLE public.bill_items ALTER COLUMN discount_percent TYPE numeric(15,12);
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS appt_users_tenant_id ON public.users(hospital_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS appt_departments_tenant_id ON public.departments(hospital_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS appt_patients_tenant_id ON public.patients(hospital_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS appt_encounters_tenant_id ON public.encounters(hospital_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS appt_bills_tenant_id ON public.bills(hospital_id,id);
CREATE UNIQUE INDEX IF NOT EXISTS appt_tariffs_tenant_id ON public.service_tariffs(hospital_id,id);

CREATE TABLE IF NOT EXISTS public.doctor_service_items (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    doctor_id uuid NOT NULL,
    tariff_id uuid NOT NULL,
    followup_tariff_id uuid,
    PRIMARY KEY (hospital_id,doctor_id),
    FOREIGN KEY (hospital_id,doctor_id) REFERENCES public.users(hospital_id,id),
    FOREIGN KEY (hospital_id,tariff_id) REFERENCES public.service_tariffs(hospital_id,id),
    FOREIGN KEY (hospital_id,followup_tariff_id) REFERENCES public.service_tariffs(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.doctor_schedules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    doctor_id uuid NOT NULL,
    day_of_week integer NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
    start_time time NOT NULL,
    end_time time NOT NULL CHECK (end_time > start_time),
    slot_duration_minutes integer NOT NULL DEFAULT 15 CHECK (slot_duration_minutes BETWEEN 5 AND 120),
    max_patients_per_slot integer NOT NULL DEFAULT 1 CHECK (max_patients_per_slot BETWEEN 1 AND 20),
    is_active boolean NOT NULL DEFAULT true,
    UNIQUE (hospital_id,doctor_id,day_of_week,start_time),
    FOREIGN KEY (hospital_id,doctor_id) REFERENCES public.users(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.doctor_leaves (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    doctor_id uuid NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
    is_active boolean NOT NULL DEFAULT true,
    FOREIGN KEY (hospital_id,doctor_id) REFERENCES public.users(hospital_id,id)
);
CREATE INDEX IF NOT EXISTS appt_active_leaves ON public.doctor_leaves(hospital_id,doctor_id,starts_at) WHERE is_active;

CREATE TABLE IF NOT EXISTS public.external_referrers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    name text NOT NULL,
    contact text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.appointments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    patient_id uuid NOT NULL,
    doctor_id uuid,
    department_id uuid,
    encounter_id uuid UNIQUE,
    bill_id uuid UNIQUE,
    referrer_id uuid,
    internal_referrer_id uuid,
    preferred_date date NOT NULL,
    slot_start timestamptz,
    slot_end timestamptz,
    seat integer CHECK (seat BETWEEN 1 AND 20),
    status text NOT NULL CHECK (status IN ('PENDING','BOOKED','CHECKED_IN','IN_PROGRESS','COMPLETED','CANCELLED','NO_SHOW')),
    visit_type text NOT NULL CHECK (visit_type IN ('NEW_VISIT','FOLLOW_UP','ONLINE_BOOKING')),
    followup_eligible boolean NOT NULL DEFAULT false,
    free_visit boolean NOT NULL DEFAULT false,
    health_card boolean NOT NULL DEFAULT false,
    remarks text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status NOT IN ('BOOKED','CHECKED_IN','IN_PROGRESS','COMPLETED') OR
        (doctor_id IS NOT NULL AND department_id IS NOT NULL AND encounter_id IS NOT NULL AND
         seat IS NOT NULL AND slot_start IS NOT NULL AND slot_end IS NOT NULL AND slot_end > slot_start)),
    CHECK (referrer_id IS NULL OR internal_referrer_id IS NULL),
    FOREIGN KEY (hospital_id,patient_id) REFERENCES public.patients(hospital_id,id),
    FOREIGN KEY (hospital_id,doctor_id) REFERENCES public.users(hospital_id,id),
    FOREIGN KEY (hospital_id,internal_referrer_id) REFERENCES public.users(hospital_id,id),
    FOREIGN KEY (hospital_id,department_id) REFERENCES public.departments(hospital_id,id),
    FOREIGN KEY (hospital_id,encounter_id) REFERENCES public.encounters(hospital_id,id),
    FOREIGN KEY (hospital_id,bill_id) REFERENCES public.bills(hospital_id,id),
    FOREIGN KEY (hospital_id,referrer_id) REFERENCES public.external_referrers(hospital_id,id)
);
ALTER TABLE public.appointments
    ADD COLUMN IF NOT EXISTS cash_change numeric(10,2) NOT NULL DEFAULT 0 CHECK (cash_change >= 0);
CREATE UNIQUE INDEX IF NOT EXISTS appt_active_slot_seat
    ON public.appointments(hospital_id,doctor_id,slot_start,seat)
    WHERE status IN ('BOOKED','CHECKED_IN','IN_PROGRESS','COMPLETED');
CREATE INDEX IF NOT EXISTS appt_tenant_date ON public.appointments(hospital_id,preferred_date,status);
CREATE INDEX IF NOT EXISTS appt_follow_up ON public.appointments(hospital_id,patient_id,doctor_id,preferred_date);

DO $$
DECLARE name text;
DECLARE role_name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['appointments','doctor_service_items','doctor_schedules','doctor_leaves','external_referrers'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',name);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',name);
        EXECUTE format('DROP POLICY IF EXISTS appt_tenant_only ON public.%I',name);
        EXECUTE format('CREATE POLICY appt_tenant_only ON public.%I USING (hospital_id=public.hms_current_hospital_id()) WITH CHECK (hospital_id=public.hms_current_hospital_id())',name);
        FOREACH role_name IN ARRAY ARRAY['anon','authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
                EXECUTE format('REVOKE ALL ON public.%I FROM %I',name,role_name);
            END IF;
        END LOOP;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
            EXECUTE format('GRANT SELECT,INSERT,UPDATE ON public.%I TO hms_runtime',name);
        END IF;
    END LOOP;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
        GRANT UPDATE (is_active,is_appointment_applicable) ON public.departments TO hms_runtime;
        GRANT UPDATE (appointment_followup_days,appointment_free_followup) ON public.hospitals TO hms_runtime;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.appt_sync_encounter() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    UPDATE public.appointments
    SET status=CASE NEW.status::text WHEN 'ADMITTED' THEN 'COMPLETED' ELSE NEW.status::text END,
        updated_at=now()
    WHERE hospital_id=NEW.hospital_id AND encounter_id=NEW.id
      AND status IN ('BOOKED','CHECKED_IN','IN_PROGRESS')
      AND NEW.status::text IN ('CHECKED_IN','IN_PROGRESS','COMPLETED','CANCELLED','ADMITTED');
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS appt_sync_encounter ON public.encounters;
CREATE TRIGGER appt_sync_encounter AFTER UPDATE OF status ON public.encounters
    FOR EACH ROW WHEN (OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION public.appt_sync_encounter();
REVOKE ALL ON FUNCTION public.appt_sync_encounter() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.patient_consultation_membership() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE rate numeric;
BEGIN
    IF EXISTS (SELECT 1 FROM public.appointments
        WHERE hospital_id=NEW.hospital_id AND encounter_id=NEW.reference_id) THEN
        RETURN NEW;
    END IF;
    SELECT p.membership_discount_percent INTO rate FROM public.bills b
    JOIN public.patients p ON (p.hospital_id,p.id)=(b.hospital_id,b.patient_id)
    WHERE b.hospital_id=NEW.hospital_id AND b.id=NEW.bill_id AND NOT p.is_deleted;
    IF coalesce(rate,0)>0 THEN
        NEW.discount_percent := rate;
        SELECT total INTO NEW.total FROM public.rcm_line_amounts(
            NEW.quantity,NEW.unit_price,rate,NEW.tax_percent,NEW.tax_inclusive
        );
    END IF;
    RETURN NEW;
END $$;

-- Opt in only on demo installations with SET LOCAL app.seed_demo_appointments = 'on'.
-- A rerun preserves existing assignments and administrator changes.
DO $$
DECLARE demo uuid := public.hms_demo_hospital_id();
DECLARE fee uuid;
BEGIN
    IF current_setting('app.seed_demo_appointments', true) IS DISTINCT FROM 'on'
       OR demo IS NULL
       OR EXISTS (SELECT 1 FROM public.service_tariffs WHERE hospital_id=demo AND service_code='DEMO-APPT') THEN
        RETURN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.users WHERE hospital_id=demo AND role='DOCTOR' AND is_active AND NOT is_deleted) THEN
        RETURN;
    END IF;
    INSERT INTO public.service_tariffs(hospital_id,service_code,service_name,category,unit_price)
    VALUES (demo,'DEMO-APPT','Demo OPD consultation','OPD_CONSULT',0) RETURNING id INTO fee;
    INSERT INTO public.departments(hospital_id,name,is_appointment_applicable)
    SELECT DISTINCT demo,department,true FROM public.users
        WHERE hospital_id=demo AND role='DOCTOR' AND is_active AND NOT is_deleted AND nullif(trim(department),'') IS NOT NULL
    ON CONFLICT DO NOTHING;
    UPDATE public.departments d SET is_appointment_applicable=true
        WHERE d.hospital_id=demo AND NOT d.is_deleted AND EXISTS (
            SELECT 1 FROM public.users u WHERE u.hospital_id=demo AND u.department=d.name
                AND u.role='DOCTOR' AND u.is_active AND NOT u.is_deleted);
    UPDATE public.users SET is_appointment_applicable=true
        WHERE hospital_id=demo AND role='DOCTOR' AND is_active AND NOT is_deleted AND nullif(trim(department),'') IS NOT NULL;
    INSERT INTO public.doctor_service_items(hospital_id,doctor_id,tariff_id)
    SELECT demo,id,fee FROM public.users WHERE hospital_id=demo AND role='DOCTOR'
        AND is_appointment_applicable AND is_active AND NOT is_deleted ON CONFLICT DO NOTHING;
    INSERT INTO public.doctor_schedules(hospital_id,doctor_id,day_of_week,start_time,end_time)
    SELECT demo,s.doctor_id,day_number,time '09:00',time '17:00'
    FROM public.doctor_service_items s CROSS JOIN generate_series(0,4) day_number
    WHERE s.hospital_id=demo AND s.tariff_id=fee ON CONFLICT DO NOTHING;
END $$;
COMMIT;
