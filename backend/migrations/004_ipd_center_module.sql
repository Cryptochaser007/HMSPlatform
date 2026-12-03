BEGIN;

CREATE UNIQUE INDEX IF NOT EXISTS ipd_one_active_bed ON public.admissions(hospital_id, bed_id)
    WHERE status='ADMITTED' AND NOT is_deleted;
CREATE UNIQUE INDEX IF NOT EXISTS ipd_one_active_patient ON public.admissions(hospital_id, patient_id)
    WHERE status='ADMITTED' AND NOT is_deleted;
CREATE UNIQUE INDEX IF NOT EXISTS ipd_one_active_encounter ON public.admissions(hospital_id, encounter_id)
    WHERE status='ADMITTED' AND NOT is_deleted;

CREATE TABLE IF NOT EXISTS public.ipd_cases (
    admission_id uuid PRIMARY KEY,
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    bill_id uuid NOT NULL UNIQUE,
    billing_stopped_at timestamptz,
    UNIQUE (hospital_id, admission_id),
    FOREIGN KEY (hospital_id, admission_id) REFERENCES public.admissions(hospital_id,id),
    FOREIGN KEY (hospital_id, bill_id) REFERENCES public.bills(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.ipd_bed_tariffs (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    bed_id uuid PRIMARY KEY,
    nursing_daily numeric(10,2) NOT NULL CHECK (nursing_daily >= 0),
    FOREIGN KEY (hospital_id,bed_id) REFERENCES public.beds(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.ipd_bed_stays (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    bed_id uuid NOT NULL,
    started_at timestamptz NOT NULL,
    ended_at timestamptz CHECK (ended_at >= started_at),
    bed_daily numeric(10,2) NOT NULL CHECK (bed_daily >= 0),
    nursing_daily numeric(10,2) NOT NULL CHECK (nursing_daily >= 0),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,bed_id) REFERENCES public.beds(hospital_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ipd_one_open_stay ON public.ipd_bed_stays(admission_id) WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS public.bed_transfer_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    from_bed_id uuid NOT NULL,
    to_bed_id uuid NOT NULL CHECK (to_bed_id <> from_bed_id),
    transferred_at timestamptz NOT NULL,
    reason text NOT NULL,
    transferred_by uuid NOT NULL,
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,from_bed_id) REFERENCES public.beds(hospital_id,id),
    FOREIGN KEY (hospital_id,to_bed_id) REFERENCES public.beds(hospital_id,id),
    FOREIGN KEY (hospital_id,transferred_by) REFERENCES public.users(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.ipd_housekeeping_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    bed_id uuid NOT NULL,
    state text NOT NULL DEFAULT 'HOUSEKEEPING' CHECK (state IN ('HOUSEKEEPING','CLEANING','COMPLETE')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,bed_id) REFERENCES public.beds(hospital_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ipd_one_open_cleaning ON public.ipd_housekeeping_tasks(bed_id) WHERE state<>'COMPLETE';

CREATE TABLE IF NOT EXISTS public.care_packages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    name varchar(120) NOT NULL,
    price numeric(10,2) NOT NULL CHECK (price >= 0),
    UNIQUE(hospital_id,id), UNIQUE(hospital_id,name)
);
CREATE TABLE IF NOT EXISTS public.package_inclusions (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    package_id uuid NOT NULL,
    charge_code varchar(100) NOT NULL,
    PRIMARY KEY (package_id,charge_code),
    FOREIGN KEY (hospital_id,package_id) REFERENCES public.care_packages(hospital_id,id)
);
CREATE TABLE IF NOT EXISTS public.ipd_case_packages (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid PRIMARY KEY,
    package_id uuid NOT NULL,
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,package_id) REFERENCES public.care_packages(hospital_id,id)
);
CREATE TABLE IF NOT EXISTS public.ipd_charge_tariffs (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    charge_code varchar(100) NOT NULL,
    price numeric(10,2) NOT NULL CHECK (price >= 0),
    PRIMARY KEY (hospital_id,charge_code)
);
ALTER TABLE public.bill_items
    ADD COLUMN IF NOT EXISTS ipd_charge_code varchar(100),
    ADD COLUMN IF NOT EXISTS ipd_source varchar(40),
    ADD COLUMN IF NOT EXISTS is_package_included boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS ipd_bill_source ON public.bill_items(bill_id,ipd_source,reference_id)
    WHERE ipd_source IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.bill_payer_splits (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    bill_id uuid NOT NULL,
    payer text NOT NULL CHECK (payer IN ('SELF_PAY','INSURANCE_TPA','CORPORATE')),
    share_bps integer NOT NULL CHECK (share_bps BETWEEN 0 AND 10000),
    PRIMARY KEY (bill_id,payer),
    FOREIGN KEY (hospital_id,bill_id) REFERENCES public.bills(hospital_id,id)
);
ALTER TABLE public.payments ADD COLUMN IF NOT EXISTS ipd_payer text
    CHECK(ipd_payer IN ('SELF_PAY','INSURANCE_TPA','CORPORATE'));

CREATE TABLE IF NOT EXISTS public.ipd_insurance_preauths (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL UNIQUE,
    insurer_name varchar(120) NOT NULL,
    tpa_name varchar(120),
    policy_number text NOT NULL,
    approved_amount numeric(12,2) NOT NULL CHECK (approved_amount >= 0),
    utilized_amount numeric(12,2) NOT NULL DEFAULT 0 CHECK (utilized_amount >= 0),
    status text NOT NULL CHECK (status IN ('SUBMITTED','APPROVED','DENIED','CLOSED')),
    preauth_reference_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (hospital_id,id),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id)
);
CREATE TABLE IF NOT EXISTS public.ipd_billing_alerts (
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    preauth_id uuid NOT NULL,
    threshold integer NOT NULL CHECK (threshold IN (80,95,100)),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(preauth_id,threshold),
    FOREIGN KEY (hospital_id,preauth_id) REFERENCES public.ipd_insurance_preauths(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.emar_schedules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    prescription_item_id uuid NOT NULL,
    administration_type text NOT NULL CHECK (administration_type IN ('SCHEDULED','IV_DRIP','STAT')),
    scheduled_time timestamptz NOT NULL,
    iv_rate_ml_hr numeric(8,2) CHECK (iv_rate_ml_hr > 0),
    CHECK ((administration_type = 'IV_DRIP') = (iv_rate_ml_hr IS NOT NULL)),
    UNIQUE(hospital_id,id), UNIQUE(admission_id,prescription_item_id,scheduled_time),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,prescription_item_id) REFERENCES public.prescription_items(hospital_id,id)
);
CREATE TABLE IF NOT EXISTS public.emar_administrations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    schedule_id uuid NOT NULL UNIQUE,
    administered_at timestamptz,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    administered_by uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('GIVEN','MISSED','HELD','REFUSED')),
    remarks text,
    CHECK ((status='GIVEN')=(administered_at IS NOT NULL)),
    CHECK (status='GIVEN' OR remarks IS NOT NULL),
    FOREIGN KEY (hospital_id,schedule_id) REFERENCES public.emar_schedules(hospital_id,id),
    FOREIGN KEY (hospital_id,administered_by) REFERENCES public.users(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.ot_schedules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    patient_id uuid NOT NULL,
    surgeon_id uuid NOT NULL,
    anesthetist_id uuid NOT NULL,
    ot_room varchar(80) NOT NULL,
    procedure_name text NOT NULL,
    scheduled_start timestamptz NOT NULL,
    actual_start timestamptz,
    actual_end timestamptz CHECK (actual_end >= actual_start),
    anesthesia_notes text,
    surgeon_fee numeric(10,2) NOT NULL CHECK (surgeon_fee >= 0),
    ot_charges numeric(10,2) NOT NULL CHECK (ot_charges >= 0),
    status text NOT NULL DEFAULT 'SCHEDULED' CHECK (status IN ('SCHEDULED','IN_PROGRESS','COMPLETED','CANCELLED')),
    UNIQUE(hospital_id,ot_room,scheduled_start),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,patient_id) REFERENCES public.patients(hospital_id,id),
    FOREIGN KEY (hospital_id,surgeon_id) REFERENCES public.users(hospital_id,id),
    FOREIGN KEY (hospital_id,anesthetist_id) REFERENCES public.users(hospital_id,id)
);

CREATE TABLE IF NOT EXISTS public.icu_telemetry_readings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL,
    bed_id uuid NOT NULL,
    device_id varchar(100),
    recorded_at timestamptz NOT NULL,
    heart_rate int, spo2 int, bp_systolic int, bp_diastolic int, resp_rate int,
    temp_celsius numeric(5,2), ventilator_mode text,
    source text NOT NULL CHECK (source IN ('MONITOR_INGEST','MANUAL_ENTRY')),
    UNIQUE (admission_id,device_id,recorded_at),
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,bed_id) REFERENCES public.beds(hospital_id,id)
);
ALTER TABLE public.icu_telemetry_readings ADD COLUMN IF NOT EXISTS encrypted_readings text;
CREATE INDEX IF NOT EXISTS ipd_icu_history ON public.icu_telemetry_readings(admission_id,recorded_at DESC);

CREATE TABLE IF NOT EXISTS public.discharge_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    specialty varchar(120) NOT NULL,
    sections jsonb NOT NULL CHECK (jsonb_typeof(sections)='array'),
    UNIQUE(hospital_id,id), UNIQUE(hospital_id,specialty)
);
CREATE TABLE IF NOT EXISTS public.ipd_discharges (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    admission_id uuid NOT NULL UNIQUE,
    template_id uuid NOT NULL,
    summary_payload text NOT NULL,
    discharge_type public.discharge_type_enum NOT NULL,
    billing_cleared boolean NOT NULL CHECK (billing_cleared),
    housekeeping_notified_at timestamptz NOT NULL,
    discharged_at timestamptz NOT NULL,
    FOREIGN KEY (hospital_id,admission_id) REFERENCES public.ipd_cases(hospital_id,admission_id),
    FOREIGN KEY (hospital_id,template_id) REFERENCES public.discharge_templates(hospital_id,id)
);

ALTER TABLE public.ipd_discharges ADD COLUMN IF NOT EXISTS finalized_by uuid;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.ipd_discharges'::regclass AND conname='ipd_discharge_author_fk') THEN
        ALTER TABLE public.ipd_discharges ADD CONSTRAINT ipd_discharge_author_fk
            FOREIGN KEY(hospital_id,finalized_by) REFERENCES public.users(hospital_id,id);
    END IF;
END $$;

DO $$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY[
        'ipd_cases','ipd_bed_tariffs','ipd_bed_stays','bed_transfer_logs','ipd_housekeeping_tasks',
        'care_packages','package_inclusions','ipd_case_packages','ipd_charge_tariffs','bill_payer_splits',
        'ipd_insurance_preauths','ipd_billing_alerts','emar_schedules','emar_administrations',
        'ot_schedules','icu_telemetry_readings','discharge_templates','ipd_discharges'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',tab);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',tab);
        EXECUTE format('DROP POLICY IF EXISTS ipd_isolation ON public.%I',tab);
        EXECUTE format('CREATE POLICY ipd_isolation ON public.%I USING (hospital_id=public.hms_current_hospital_id()) WITH CHECK (hospital_id=public.hms_current_hospital_id())',tab);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC',tab);
        IF EXISTS (SELECT FROM pg_roles WHERE rolname='anon') THEN
            EXECUTE format('REVOKE ALL ON public.%I FROM anon',tab);
        END IF;
        IF EXISTS (SELECT FROM pg_roles WHERE rolname='authenticated') THEN
            EXECUTE format('REVOKE ALL ON public.%I FROM authenticated',tab);
        END IF;
        IF EXISTS (SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
            EXECUTE format('GRANT SELECT,INSERT ON public.%I TO hms_runtime',tab);
            IF tab IN ('ipd_cases','ipd_bed_tariffs','ipd_bed_stays','ipd_housekeeping_tasks','ipd_charge_tariffs',
                       'bill_payer_splits','ipd_insurance_preauths','ot_schedules','discharge_templates') THEN
                EXECUTE format('GRANT UPDATE ON public.%I TO hms_runtime',tab);
            END IF;
        END IF;
    END LOOP;
END $$;

ALTER TABLE public.bill_items ADD COLUMN IF NOT EXISTS ipd_unpriced boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION public.ipd_refresh_bill(p_admission uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE ledger uuid;
DECLARE due numeric;
DECLARE paid numeric;
DECLARE AUTH record;
BEGIN
    SELECT bill_id INTO STRICT ledger FROM public.ipd_cases WHERE admission_id=p_admission;
    SELECT COALESCE(sum(total),0) INTO due FROM public.bill_items WHERE bill_id=ledger AND NOT is_deleted;
    SELECT COALESCE(sum(amount),0) INTO paid FROM public.payments WHERE bill_id=ledger AND NOT is_deleted;
    UPDATE public.bills SET subtotal=due, total_amount=due,
      payment_status=(CASE WHEN paid>=due THEN 'PAID' WHEN paid>0 THEN 'PARTIAL' ELSE 'PENDING' END)::public.payment_status_enum,
      updated_at=clock_timestamp() WHERE id=ledger;
    UPDATE public.ipd_insurance_preauths AS p
      SET utilized_amount=round(due * COALESCE((SELECT share_bps FROM public.bill_payer_splits
          WHERE bill_id=ledger AND payer='INSURANCE_TPA'),0)/10000,2), updated_at=clock_timestamp()
      WHERE p.admission_id=p_admission RETURNING p.id,p.approved_amount,p.utilized_amount,p.status INTO AUTH;
    IF FOUND AND AUTH.status='APPROVED' AND AUTH.approved_amount>0 THEN
        INSERT INTO public.ipd_billing_alerts(preauth_id,threshold)
        SELECT AUTH.id,t FROM unnest(ARRAY[80,95,100]) AS x(t)
        WHERE CASE WHEN t=100 THEN AUTH.utilized_amount>AUTH.approved_amount
              ELSE AUTH.utilized_amount*100>=AUTH.approved_amount*t END
        ON CONFLICT DO NOTHING;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.ipd_post_charge(
    p_admission uuid, p_source text, p_reference uuid, p_code text,
    p_type public.bill_item_type_enum, p_description text, p_price numeric, p_quantity int DEFAULT 1
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE ledger uuid;
DECLARE stopped_at timestamptz;
DECLARE included boolean;
DECLARE price numeric;
BEGIN
    -- Transfers, source triggers, settlement and discharge serialize on the admission.
    PERFORM 1 FROM public.admissions WHERE id=p_admission AND status='ADMITTED' AND NOT is_deleted FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Active IPD admission required' USING ERRCODE='23514'; END IF;
    SELECT bill_id,billing_stopped_at INTO STRICT ledger,stopped_at
    FROM public.ipd_cases WHERE admission_id=p_admission;
    IF EXISTS (SELECT FROM public.bill_items WHERE bill_id=ledger AND ipd_source=p_source AND reference_id=p_reference)
    THEN RETURN; END IF;
    IF stopped_at IS NOT NULL THEN
        -- A late billable event invalidates clearance without blocking bedside care.
        INSERT INTO public.ipd_bed_stays(admission_id,bed_id,started_at,bed_daily,nursing_daily)
        SELECT admission_id,bed_id,stopped_at,bed_daily,nursing_daily
        FROM public.ipd_bed_stays WHERE admission_id=p_admission AND ended_at=stopped_at
        ORDER BY started_at DESC LIMIT 1;
        UPDATE public.ipd_cases SET billing_stopped_at=NULL WHERE admission_id=p_admission;
    END IF;
    SELECT EXISTS (
        SELECT FROM public.ipd_case_packages cp JOIN public.package_inclusions pi ON pi.package_id=cp.package_id
          AND pi.hospital_id=cp.hospital_id
        WHERE cp.admission_id=p_admission AND pi.charge_code=p_code
    ) INTO included;
    price := COALESCE(p_price,(SELECT t.price FROM public.ipd_charge_tariffs t
                 WHERE t.charge_code=p_code AND t.hospital_id=public.hms_current_hospital_id()));
    INSERT INTO public.bill_items(bill_id,item_type,description,quantity,unit_price,total,reference_id,
                                  ipd_source,ipd_charge_code,is_package_included,ipd_unpriced)
    VALUES (ledger,p_type,p_description,p_quantity,COALESCE(price,0),
            CASE WHEN included THEN 0 ELSE COALESCE(price,0)*p_quantity END,
            p_reference,p_source,p_code,included,price IS NULL AND NOT included)
    ON CONFLICT DO NOTHING;
    PERFORM public.ipd_refresh_bill(p_admission);
END $$;

CREATE OR REPLACE FUNCTION public.ipd_post_ancillary() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE target_encounter uuid;
DECLARE target_admission uuid;
DECLARE charge_code text;
DECLARE charge_type public.bill_item_type_enum;
DECLARE charge_label text;
DECLARE unit_price numeric;
DECLARE qty int := 1;
BEGIN
    IF TG_TABLE_NAME='dispensings' THEN
        SELECT p.encounter_id, di.mrp, 'Medication dispense', NEW.quantity_dispensed
          INTO target_encounter,unit_price,charge_label,qty
        FROM public.prescription_items i JOIN public.prescriptions p ON p.id=i.prescription_id
        JOIN public.drug_inventory di ON di.id=NEW.drug_inventory_id
        JOIN public.encounters e ON e.id=p.encounter_id
        WHERE i.id=NEW.prescription_item_id AND e.patient_id=NEW.patient_id
          AND i.hospital_id=NEW.hospital_id;
        charge_code := 'MEDICINE';
        charge_type := 'MEDICINE';
    ELSE
        target_encounter := NEW.encounter_id;
        IF TG_TABLE_NAME='lab_orders' THEN
            SELECT t.price,'LAB:'||t.code INTO STRICT unit_price,charge_code
              FROM public.lab_tests t WHERE t.id=NEW.test_id AND t.hospital_id=NEW.hospital_id;
            charge_type := 'LAB_TEST';
            charge_label := 'Lab order';
        ELSIF TG_TABLE_NAME='radiology_orders' THEN
            charge_code := 'RADIOLOGY:'||NEW.modality::text;
            charge_type := 'RADIOLOGY';
            charge_label := 'Radiology order';
        ELSE
            IF NEW.is_amendment OR NEW.note_type::text NOT IN ('SOAP','PROGRESS')
               OR NOT EXISTS (SELECT FROM public.users WHERE id=NEW.author_id AND role::text='DOCTOR')
            THEN RETURN NEW; END IF;
            charge_code := 'WARD_ROUND';
            charge_type := 'CONSULTATION';
            charge_label := 'Ward round';
        END IF;
    END IF;
    SELECT a.id INTO target_admission FROM public.admissions a JOIN public.ipd_cases c ON c.admission_id=a.id
    WHERE a.hospital_id=NEW.hospital_id AND a.encounter_id=target_encounter AND a.status='ADMITTED'
      AND NOT a.is_deleted;
    IF FOUND THEN
       PERFORM public.ipd_post_charge(target_admission,TG_TABLE_NAME,NEW.id,charge_code,
                                     charge_type,charge_label,unit_price,qty);
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['lab_orders','radiology_orders','clinical_notes','dispensings'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS ipd_post_ancillary ON public.%I',tab);
        EXECUTE format('CREATE TRIGGER ipd_post_ancillary AFTER INSERT ON public.%I FOR EACH ROW EXECUTE FUNCTION public.ipd_post_ancillary()',tab);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION public.ipd_discharge_housekeeping() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    INSERT INTO public.ipd_housekeeping_tasks(admission_id,bed_id)
    SELECT NEW.admission_id,bed_id FROM public.admissions WHERE id=NEW.admission_id;
    UPDATE public.beds SET status='RESERVED',updated_at=clock_timestamp()
      WHERE id=(SELECT bed_id FROM public.admissions WHERE id=NEW.admission_id);
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS ipd_discharge_housekeeping ON public.ipd_discharges;
CREATE TRIGGER ipd_discharge_housekeeping AFTER INSERT ON public.ipd_discharges
    FOR EACH ROW EXECUTE FUNCTION public.ipd_discharge_housekeeping();

CREATE OR REPLACE FUNCTION public.ipd_guard_legacy_bill() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF TG_TABLE_NAME='payments' THEN
        IF NEW.ipd_payer IS NULL AND EXISTS (SELECT FROM public.ipd_cases WHERE bill_id=NEW.bill_id)
        THEN RAISE EXCEPTION 'Use IPD payer settlement for this bill' USING ERRCODE='23514'; END IF;
    ELSIF NEW.payment_status='CANCELLED' AND EXISTS (SELECT FROM public.ipd_cases WHERE bill_id=NEW.id)
    THEN RAISE EXCEPTION 'The active inpatient ledger cannot be cancelled' USING ERRCODE='23514'; END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS ipd_guard_legacy_payment ON public.payments;
CREATE TRIGGER ipd_guard_legacy_payment BEFORE INSERT ON public.payments
    FOR EACH ROW EXECUTE FUNCTION public.ipd_guard_legacy_bill();
DROP TRIGGER IF EXISTS ipd_guard_legacy_bill ON public.bills;
CREATE TRIGGER ipd_guard_legacy_bill BEFORE UPDATE OF payment_status ON public.bills
    FOR EACH ROW EXECUTE FUNCTION public.ipd_guard_legacy_bill();

REVOKE EXECUTE ON FUNCTION public.ipd_refresh_bill(uuid),
    public.ipd_post_charge(uuid,text,uuid,text,public.bill_item_type_enum,text,numeric,int),
    public.ipd_post_ancillary(), public.ipd_guard_legacy_bill(), public.ipd_discharge_housekeeping() FROM PUBLIC;
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
        GRANT EXECUTE ON FUNCTION public.ipd_refresh_bill(uuid),
            public.ipd_post_charge(uuid,text,uuid,text,public.bill_item_type_enum,text,numeric,int) TO hms_runtime;
    END IF;
END $$;

COMMIT;
