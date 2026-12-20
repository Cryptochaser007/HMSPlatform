BEGIN;
ALTER TABLE public.patients
  ADD COLUMN IF NOT EXISTS staff_employee_id uuid,
  ADD COLUMN IF NOT EXISTS staff_approved_by uuid;

CREATE UNIQUE INDEX IF NOT EXISTS patient_staff_membership_once
ON public.patients (hospital_id,staff_employee_id)
WHERE NOT is_deleted AND staff_employee_id IS NOT NULL;

-- Invoker rights and the active tenant scope apply to both appointment and walk-in pricing.
CREATE OR REPLACE FUNCTION public.hms_membership_rate(p public.patients)
RETURNS numeric LANGUAGE sql STABLE SET search_path=pg_catalog,public AS $$
  SELECT CASE
    WHEN p.hospital_id IS DISTINCT FROM public.hms_current_hospital_id() OR p.is_deleted THEN 0
    WHEN p.membership_scheme='Senior Citizen (10%)' AND p.membership_discount_percent=10
      AND p.date_of_birth_estimated IS FALSE
      AND (p.date_of_birth + interval '60 years')::date <= (now() AT TIME ZONE 'Asia/Kolkata')::date THEN 10
    WHEN p.membership_scheme='Staff (25%)' AND p.membership_discount_percent=25
      AND p.staff_approved_by IS NOT NULL AND EXISTS (
        SELECT FROM public.staff_directory s JOIN public.users u
          ON (u.hospital_id,u.id)=(s.hospital_id,s.user_id)
        WHERE s.hospital_id=p.hospital_id AND s.user_id=p.staff_employee_id
          AND u.is_active AND NOT u.is_deleted
      ) THEN 25
    ELSE 0 END::numeric
$$;
REVOKE ALL ON FUNCTION public.hms_membership_rate(public.patients) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
    GRANT EXECUTE ON FUNCTION public.hms_membership_rate(public.patients) TO hms_runtime;
  END IF;
END $$;

CREATE OR REPLACE FUNCTION public.patient_consultation_membership() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE rate numeric;
BEGIN
    IF EXISTS (SELECT 1 FROM public.appointments
        WHERE hospital_id=NEW.hospital_id AND encounter_id=NEW.reference_id) THEN
        RETURN NEW;
    END IF;
    SELECT public.hms_membership_rate(p) INTO rate FROM public.bills b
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
COMMIT;
