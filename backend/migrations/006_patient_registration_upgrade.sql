BEGIN;

ALTER TYPE public.consent_type_enum ADD VALUE IF NOT EXISTS 'TREATMENT';
ALTER TYPE public.consent_type_enum ADD VALUE IF NOT EXISTS 'DATA_PROCESSING';
ALTER TYPE public.consent_type_enum ADD VALUE IF NOT EXISTS 'DATA_SHARING';
ALTER TYPE public.consent_type_enum ADD VALUE IF NOT EXISTS 'ABDM_LINKING';

-- The ORM already describes these optional consent attributes. Keep them nullable for older rows.
ALTER TABLE public.consents
    ADD COLUMN IF NOT EXISTS revoked_reason text,
    ADD COLUMN IF NOT EXISTS consent_artifact_id varchar(255),
    ADD COLUMN IF NOT EXISTS digital_signature varchar(512),
    ADD COLUMN IF NOT EXISTS ip_address varchar(45);

ALTER TABLE public.patients
    ADD COLUMN IF NOT EXISTS salutation varchar(8),
    ADD COLUMN IF NOT EXISTS middle_name text,
    ADD COLUMN IF NOT EXISTS landline_number text,
    ADD COLUMN IF NOT EXISTS country varchar(80) NOT NULL DEFAULT 'India',
    ADD COLUMN IF NOT EXISTS district varchar(100),
    ADD COLUMN IF NOT EXISTS membership_scheme varchar(48) NOT NULL DEFAULT 'General (0%)',
    ADD COLUMN IF NOT EXISTS membership_discount_percent numeric(5,2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS marital_status varchar(20),
    ADD COLUMN IF NOT EXISTS notifications_enabled boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS notification_channels jsonb NOT NULL DEFAULT '[]',
    ADD COLUMN IF NOT EXISTS employer_info text,
    ADD COLUMN IF NOT EXISTS previous_last_name text,
    ADD COLUMN IF NOT EXISTS occupation text,
    ADD COLUMN IF NOT EXISTS pan_number text,
    ADD COLUMN IF NOT EXISTS is_dialysis_patient boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS date_of_birth_estimated boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS permanent_address jsonb,
    ADD COLUMN IF NOT EXISTS guarantor_info jsonb,
    ADD COLUMN IF NOT EXISTS insurance_info jsonb,
    ADD COLUMN IF NOT EXISTS emergency_details jsonb,
    ADD COLUMN IF NOT EXISTS additional_demographics jsonb,
    ADD COLUMN IF NOT EXISTS phone_search_hash varchar(64),
    ADD COLUMN IF NOT EXISTS name_search_tokens jsonb,
    ADD COLUMN IF NOT EXISTS photo_object_key text;

CREATE INDEX IF NOT EXISTS patient_lookup_phone ON public.patients(hospital_id,phone_search_hash)
    WHERE NOT is_deleted AND phone_search_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS patient_lookup_name_tokens ON public.patients USING gin(name_search_tokens jsonb_path_ops)
    WHERE NOT is_deleted;
CREATE INDEX IF NOT EXISTS patient_lookup_legacy_phone ON public.patients(hospital_id)
    WHERE NOT is_deleted AND phone_search_hash IS NULL;

-- Apply after 005_billing_tariffs_and_ledger.sql. Capture the approved patient
-- membership rate on new automated consultation lines; other prices are independent.
CREATE OR REPLACE FUNCTION public.patient_consultation_membership() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE rate numeric;
BEGIN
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
DROP TRIGGER IF EXISTS patient_consultation_membership ON public.bill_items;
CREATE TRIGGER patient_consultation_membership BEFORE INSERT ON public.bill_items
    FOR EACH ROW WHEN (
      NEW.ipd_source='encounters' AND NEW.item_type='CONSULTATION'
      AND NEW.rcm_department='OPD' AND NOT NEW.is_package_included
    ) EXECUTE FUNCTION public.patient_consultation_membership();
REVOKE ALL ON FUNCTION public.patient_consultation_membership() FROM PUBLIC;
COMMIT;
