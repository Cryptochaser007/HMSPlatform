BEGIN;

-- Apply after 004_ipd_center_module.sql. The staff migration also uses prefix 005.
ALTER TABLE public.bills ADD COLUMN IF NOT EXISTS reference_id uuid,
    ADD COLUMN IF NOT EXISTS rcm_adjustment numeric(12,2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS rcm_legacy_total numeric(12,2);
ALTER TABLE public.bill_items ADD COLUMN IF NOT EXISTS rcm_department text,
    ADD COLUMN IF NOT EXISTS hsn_sac_code varchar(20),
    ADD COLUMN IF NOT EXISTS tax_inclusive boolean NOT NULL DEFAULT false;
ALTER TABLE public.drug_inventory ADD COLUMN IF NOT EXISTS gst_percentage numeric(5,2)
    CHECK (gst_percentage BETWEEN 0 AND 100);
ALTER TABLE public.payments ALTER COLUMN transaction_reference TYPE text;

CREATE UNIQUE INDEX IF NOT EXISTS rcm_bill_reference ON public.bills(hospital_id,reference_id)
    WHERE reference_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS rcm_item_reference ON public.bill_items(hospital_id,ipd_source,reference_id)
    WHERE ipd_source IS NOT NULL AND reference_id IS NOT NULL AND rcm_department IS NOT NULL;
CREATE INDEX IF NOT EXISTS rcm_bill_encounter ON public.bills(hospital_id,encounter_id,created_at);
CREATE INDEX IF NOT EXISTS rcm_payments_period ON public.payments(hospital_id,payment_date);
CREATE UNIQUE INDEX IF NOT EXISTS rcm_payment_bill_key ON public.payments(hospital_id,bill_id,id);

CREATE TABLE IF NOT EXISTS public.service_tariffs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id() REFERENCES public.hospitals(id),
    service_code varchar(100) NOT NULL CHECK (length(trim(service_code)) > 0),
    service_name varchar(200) NOT NULL CHECK (length(trim(service_name)) > 0),
    category text NOT NULL CHECK (category IN ('OPD_CONSULT','IPD_BED','LAB','RADIOLOGY','PROCEDURE','NURSING','CONSUMABLE')),
    unit_price numeric(10,2) NOT NULL CHECK (unit_price >= 0),
    gst_percentage numeric(5,2) NOT NULL DEFAULT 0 CHECK (gst_percentage BETWEEN 0 AND 100),
    hsn_sac_code varchar(20),
    is_active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(hospital_id,service_code)
);
CREATE TABLE IF NOT EXISTS public.bill_refunds (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
    bill_id uuid NOT NULL,
    payment_id uuid NOT NULL,
    amount numeric(12,2) NOT NULL CHECK(amount > 0),
    credit_amount numeric(12,2) NOT NULL DEFAULT 0 CHECK(credit_amount BETWEEN 0 AND amount),
    reason text NOT NULL,
    refund_method public.payment_method_enum NOT NULL,
    refunded_by uuid NOT NULL,
    refunded_at timestamptz NOT NULL DEFAULT now(),
    credit_note_number varchar(50) NOT NULL UNIQUE,
    FOREIGN KEY(hospital_id,bill_id,payment_id) REFERENCES public.payments(hospital_id,bill_id,id),
    FOREIGN KEY(hospital_id,refunded_by) REFERENCES public.users(hospital_id,id)
);
CREATE INDEX IF NOT EXISTS rcm_refund_bill ON public.bill_refunds(hospital_id,bill_id,payment_id);
CREATE INDEX IF NOT EXISTS rcm_refund_period ON public.bill_refunds(hospital_id,refunded_at);

-- Numbers are globally sequential per document kind and IST month, preserving the existing
-- globally unique receipts. The counter is private and allocation rolls back with its document.
CREATE TABLE IF NOT EXISTS public.rcm_document_counters (
    prefix text NOT NULL,
    month text NOT NULL,
    last_number bigint NOT NULL,
    PRIMARY KEY(prefix,month)
);
REVOKE ALL ON public.rcm_document_counters FROM PUBLIC, anon, authenticated, service_role;
CREATE OR REPLACE FUNCTION public.rcm_next_document(p_prefix text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE month_key text := to_char(statement_timestamp() AT TIME ZONE 'Asia/Kolkata','YYYYMM');
DECLARE n bigint;
BEGIN
    IF public.hms_current_hospital_id() IS NULL OR p_prefix NOT IN ('RCP','CN') THEN
        RAISE EXCEPTION 'Invalid billing numbering context' USING ERRCODE='42501';
    END IF;
    INSERT INTO public.rcm_document_counters(prefix,month,last_number) VALUES(p_prefix,month_key,1)
    ON CONFLICT(prefix,month) DO UPDATE SET last_number=rcm_document_counters.last_number+1
    RETURNING last_number INTO n;
    RETURN p_prefix||'-'||month_key||'-'||lpad(n::text,greatest(4,length(n::text)),'0');
END $$;

DO $$
DECLARE tab text;
BEGIN
    FOREACH tab IN ARRAY ARRAY['service_tariffs','bill_refunds'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',tab);
        EXECUTE format('ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',tab);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON public.%I',tab);
        EXECUTE format('CREATE POLICY tenant_isolation ON public.%I USING (hospital_id=public.hms_current_hospital_id()) WITH CHECK (hospital_id=public.hms_current_hospital_id())',tab);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated, service_role',tab);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION public.rcm_protect_history() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF TG_TABLE_NAME IN ('payments','bill_refunds') OR TG_OP='DELETE' THEN
        RAISE EXCEPTION 'Billing history is append-only' USING ERRCODE='23514';
    END IF;
    IF NEW.is_deleted IS DISTINCT FROM OLD.is_deleted THEN
        RAISE EXCEPTION 'Bills must be cancelled or credited' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS rcm_protect_history ON public.bills;
CREATE TRIGGER rcm_protect_history BEFORE DELETE OR UPDATE OF is_deleted ON public.bills
    FOR EACH ROW EXECUTE FUNCTION public.rcm_protect_history();
DROP TRIGGER IF EXISTS rcm_protect_history ON public.payments;
CREATE TRIGGER rcm_protect_history BEFORE UPDATE OR DELETE ON public.payments
    FOR EACH ROW EXECUTE FUNCTION public.rcm_protect_history();
DROP TRIGGER IF EXISTS rcm_protect_history ON public.bill_items;
CREATE TRIGGER rcm_protect_history BEFORE DELETE OR UPDATE OF is_deleted ON public.bill_items
    FOR EACH ROW EXECUTE FUNCTION public.rcm_protect_history();
DROP TRIGGER IF EXISTS rcm_protect_history ON public.bill_refunds;
CREATE TRIGGER rcm_protect_history BEFORE UPDATE OR DELETE ON public.bill_refunds
    FOR EACH ROW EXECUTE FUNCTION public.rcm_protect_history();

CREATE OR REPLACE FUNCTION public.rcm_line_amounts(
    p_quantity integer, p_price numeric, p_discount numeric, p_rate numeric, p_inclusive boolean
) RETURNS TABLE(base numeric, discount numeric, tax numeric, total numeric)
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public AS $$
    WITH gross AS (
      SELECT round(p_quantity*p_price,2) AS amount
    ), values_at_price AS (
      SELECT amount, round(amount*(100-p_discount)/100,2) AS net FROM gross
    ), taxable AS (
      SELECT CASE WHEN p_inclusive THEN round(amount*100/(100+p_rate),2) ELSE amount END AS gross_base,
             CASE WHEN p_inclusive THEN round(net*100/(100+p_rate),2) ELSE net END AS net_base, net
      FROM values_at_price
    )
    SELECT gross_base,gross_base-net_base,
           CASE WHEN p_inclusive THEN net-net_base ELSE round(net_base*p_rate/100,2) END,
           CASE WHEN p_inclusive THEN net ELSE net_base+round(net_base*p_rate/100,2) END
    FROM taxable
$$;

-- Existing IPD and general billing now use the same totals and insurance thresholds.
CREATE OR REPLACE FUNCTION public.rcm_refresh_bill(p_bill uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE ledger public.bills%ROWTYPE;
DECLARE totals record;
DECLARE refunds record;
DECLARE received numeric;
DECLARE due numeric;
DECLARE auth record;
BEGIN
    SELECT * INTO STRICT ledger FROM public.bills
      WHERE id=p_bill AND hospital_id=public.hms_current_hospital_id() AND NOT is_deleted FOR UPDATE;
    SELECT coalesce(sum(a.base),0) AS base,coalesce(sum(a.discount),0) AS discounts,
           coalesce(sum(a.tax),0) AS taxes,coalesce(sum(a.total),0) AS gross
      INTO totals FROM public.bill_items i
      CROSS JOIN LATERAL public.rcm_line_amounts(i.quantity,i.unit_price,i.discount_percent,i.tax_percent,i.tax_inclusive) a
      WHERE i.bill_id=p_bill AND i.hospital_id=ledger.hospital_id AND NOT i.is_deleted AND NOT i.is_package_included;
    SELECT coalesce(sum(amount),0) AS paid_back,coalesce(sum(credit_amount),0) AS credits INTO refunds
      FROM public.bill_refunds WHERE bill_id=p_bill AND hospital_id=ledger.hospital_id;
    SELECT coalesce(sum(amount),0)-refunds.paid_back INTO received FROM public.payments
      WHERE bill_id=p_bill AND hospital_id=ledger.hospital_id AND NOT is_deleted;
    due := greatest(coalesce(ledger.rcm_legacy_total,totals.gross-ledger.rcm_adjustment)-refunds.credits,0);
    UPDATE public.bills SET subtotal=CASE WHEN ledger.rcm_legacy_total IS NOT NULL THEN ledger.subtotal ELSE totals.base END,
        discount_amount=CASE WHEN ledger.rcm_legacy_total IS NOT NULL THEN ledger.discount_amount ELSE totals.discounts+ledger.rcm_adjustment END,
        tax_amount=CASE WHEN ledger.rcm_legacy_total IS NOT NULL THEN ledger.tax_amount ELSE totals.taxes END,total_amount=due,
        payment_status=(CASE
           WHEN ledger.payment_status='CANCELLED' THEN 'CANCELLED'
           WHEN refunds.credits>0 AND due=0 AND received=0 THEN 'REFUNDED'
           WHEN received>=due AND NOT EXISTS (
               SELECT 1 FROM public.bill_items WHERE bill_id=p_bill AND hospital_id=ledger.hospital_id
                 AND ipd_unpriced AND NOT is_deleted
           ) THEN 'PAID'
           WHEN received>0 THEN 'PARTIAL' ELSE 'PENDING' END)::public.payment_status_enum,
        updated_at=clock_timestamp()
      WHERE id=p_bill;
    UPDATE public.ipd_insurance_preauths AS p SET
      utilized_amount=greatest(round((due+refunds.credits)*coalesce((SELECT share_bps FROM public.bill_payer_splits
        WHERE bill_id=p_bill AND hospital_id=ledger.hospital_id AND payer='INSURANCE_TPA'),0)/10000,2)
        -coalesce((SELECT sum(r.credit_amount) FROM public.bill_refunds r JOIN public.payments pay
          ON (pay.hospital_id,pay.bill_id,pay.id)=(r.hospital_id,r.bill_id,r.payment_id)
          WHERE r.hospital_id=ledger.hospital_id AND r.bill_id=p_bill AND pay.ipd_payer='INSURANCE_TPA'),0),0),
      updated_at=clock_timestamp()
      FROM public.ipd_cases c WHERE c.bill_id=p_bill AND (p.hospital_id,p.admission_id)=(c.hospital_id,c.admission_id)
      RETURNING p.id,p.approved_amount,p.utilized_amount,p.status INTO auth;
    IF FOUND AND auth.status='APPROVED' AND auth.approved_amount>0 THEN
        INSERT INTO public.ipd_billing_alerts(preauth_id,threshold)
        SELECT auth.id,t FROM unnest(ARRAY[80,95,100]) AS x(t)
        WHERE CASE WHEN t=100 THEN auth.utilized_amount>auth.approved_amount
              ELSE auth.utilized_amount*100>=auth.approved_amount*t END
        ON CONFLICT DO NOTHING;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.ipd_refresh_bill(p_admission uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE ledger uuid;
BEGIN
    SELECT bill_id INTO STRICT ledger FROM public.ipd_cases
    WHERE hospital_id=public.hms_current_hospital_id() AND admission_id=p_admission;
    PERFORM public.rcm_refresh_bill(ledger);
END $$;

-- Use the same lock and canonical JSON as app.core.audit for database-generated charges.
CREATE OR REPLACE FUNCTION public.rcm_audit_charge(p_actor uuid,p_item uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE hid uuid := public.hms_current_hospital_id();
DECLARE log_id uuid := gen_random_uuid();
DECLARE stamp timestamptz;
DECLARE stamp_iso text;
DECLARE prior text;
DECLARE canonical text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('audit:'||hid::text,0));
    stamp := clock_timestamp();
    stamp_iso := to_char(stamp AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS') ||
        CASE WHEN mod(extract(microseconds FROM stamp)::bigint,1000000)=0 THEN ''
             ELSE '.'||to_char(stamp AT TIME ZONE 'UTC','US') END;
    stamp_iso := stamp_iso||'+00:00';
    SELECT hash_chain INTO prior FROM public.audit_logs WHERE hospital_id=hid
        ORDER BY created_at DESC,id DESC LIMIT 1;
    canonical := format('{"action": "CREATE", "created_at": %s, "entity_id": %s, "entity_type": "BillItem", "id": %s, "new_value": null, "old_value": null, "user_id": %s}',
        to_json(stamp_iso),to_json(p_item::text),to_json(log_id::text),coalesce(to_json(p_actor::text)::text,'null'));
    INSERT INTO public.audit_logs(id,hospital_id,user_id,action,entity_type,entity_id,hash_chain,created_at)
        VALUES(log_id,hid,p_actor,'CREATE','BillItem',p_item,
            encode(sha256(convert_to(coalesce(prior,'GENESIS')||canonical,'UTF8')),'hex'),stamp);
END $$;

CREATE OR REPLACE FUNCTION public.rcm_post_service_charge(
    p_bill uuid, p_admission uuid, p_source text, p_reference uuid, p_code text,
    p_type public.bill_item_type_enum, p_department text, p_description text,
    p_price numeric, p_quantity integer, p_tax numeric, p_hsn text, p_inclusive boolean,
    p_discount numeric, p_actor uuid
) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE hid uuid := public.hms_current_hospital_id();
DECLARE ledger uuid := p_bill;
DECLARE stopped timestamptz;
DECLARE included boolean := false;
DECLARE item uuid;
BEGIN
    IF p_admission IS NOT NULL THEN
        PERFORM 1 FROM public.admissions WHERE hospital_id=hid AND id=p_admission
            AND status='ADMITTED' AND NOT is_deleted FOR UPDATE;
        IF NOT FOUND THEN RAISE EXCEPTION 'Active IPD admission required' USING ERRCODE='23514'; END IF;
        SELECT bill_id,billing_stopped_at INTO STRICT ledger,stopped FROM public.ipd_cases
            WHERE hospital_id=hid AND admission_id=p_admission;
    END IF;
    PERFORM 1 FROM public.bills WHERE id=ledger AND hospital_id=hid AND NOT is_deleted FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Bill not found' USING ERRCODE='23514'; END IF;
    SELECT id INTO item FROM public.bill_items WHERE hospital_id=hid AND ipd_source=p_source
      AND reference_id=p_reference AND (bill_id=ledger OR rcm_department IS NOT NULL) LIMIT 1;
    IF FOUND THEN RETURN item; END IF;
    IF stopped IS NOT NULL THEN
        INSERT INTO public.ipd_bed_stays(admission_id,bed_id,started_at,bed_daily,nursing_daily)
        SELECT admission_id,bed_id,stopped,bed_daily,nursing_daily FROM public.ipd_bed_stays
        WHERE hospital_id=hid AND admission_id=p_admission AND ended_at=stopped
        ORDER BY started_at DESC LIMIT 1;
        UPDATE public.ipd_cases SET billing_stopped_at=NULL WHERE hospital_id=hid AND admission_id=p_admission;
    END IF;
    IF p_admission IS NOT NULL THEN
        SELECT EXISTS (SELECT 1 FROM public.ipd_case_packages cp JOIN public.package_inclusions pi
          ON (pi.hospital_id,pi.package_id)=(cp.hospital_id,cp.package_id)
          WHERE cp.hospital_id=hid AND cp.admission_id=p_admission AND pi.charge_code=p_code) INTO included;
    END IF;
    INSERT INTO public.bill_items(
        bill_id,item_type,description,quantity,unit_price,discount_percent,tax_percent,total,reference_id,
        ipd_source,ipd_charge_code,is_package_included,ipd_unpriced,rcm_department,hsn_sac_code,tax_inclusive
    ) SELECT ledger,p_type,p_description,p_quantity,coalesce(p_price,0),p_discount,p_tax,
        CASE WHEN included THEN 0 ELSE a.total END,p_reference,p_source,p_code,included,
        p_price IS NULL AND NOT included,p_department,p_hsn,p_inclusive
      FROM public.rcm_line_amounts(p_quantity,coalesce(p_price,0),p_discount,p_tax,p_inclusive) a
      RETURNING id INTO item;
    PERFORM public.rcm_refresh_bill(ledger);
    PERFORM public.rcm_audit_charge(p_actor,item);
    RETURN item;
END $$;

CREATE OR REPLACE FUNCTION public.ipd_post_charge(
    p_admission uuid,p_source text,p_reference uuid,p_code text,p_type public.bill_item_type_enum,
    p_description text,p_price numeric,p_quantity int DEFAULT 1
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE tariff record;
DECLARE rate numeric;
DECLARE actor uuid;
BEGIN
    SELECT unit_price,gst_percentage,hsn_sac_code INTO tariff FROM public.service_tariffs
        WHERE hospital_id=public.hms_current_hospital_id() AND service_code=p_code AND is_active;
    rate := coalesce(p_price,tariff.unit_price,(SELECT price FROM public.ipd_charge_tariffs
        WHERE hospital_id=public.hms_current_hospital_id() AND charge_code=p_code));
    SELECT coalesce(nullif(current_setting('app.current_user_id',true),'')::uuid,admitted_by)
        INTO actor FROM public.admissions WHERE id=p_admission
        AND hospital_id=public.hms_current_hospital_id();
    PERFORM public.rcm_post_service_charge(NULL,p_admission,p_source,p_reference,p_code,p_type,'IPD',
        p_description,rate,p_quantity,coalesce(tariff.gst_percentage,0),tariff.hsn_sac_code,false,0,actor);
END $$;

-- Reuse the existing 004 trigger names, including its ward-round rule. New events share an
-- encounter ledger until it is paid; later charges create an auditable supplementary invoice.
CREATE OR REPLACE FUNCTION public.ipd_post_ancillary() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE hid uuid := public.hms_current_hospital_id();
DECLARE visit public.encounters%ROWTYPE;
DECLARE target uuid;
DECLARE patient uuid;
DECLARE actor uuid;
DECLARE admission uuid;
DECLARE ledger uuid;
DECLARE code text;
DECLARE candidates text[];
DECLARE tariff record;
DECLARE kind public.bill_item_type_enum;
DECLARE dept text;
DECLARE label text;
DECLARE price numeric;
DECLARE tax numeric := 0;
DECLARE hsn text;
DECLARE qty integer := 1;
DECLARE inclusive boolean := false;
BEGIN
    IF hid IS DISTINCT FROM NEW.hospital_id THEN
        -- Database maintenance without an authenticated tenant must not generate revenue.
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME='encounters' THEN
        target := NEW.id;
        patient := NEW.patient_id;
        actor := coalesce(nullif(current_setting('app.current_user_id',true),'')::uuid,NEW.doctor_id);
        candidates := ARRAY['OPD:DOCTOR:'||upper(NEW.doctor_id::text),'OPD:DEPARTMENT:'||upper(trim(NEW.department)),'OPD:CONSULTATION'];
        kind := 'CONSULTATION'; dept := 'OPD'; label := 'OPD consultation';
    ELSIF TG_TABLE_NAME='dispensings' THEN
        SELECT p.encounter_id,NEW.patient_id,NEW.dispensed_by,d.name,
          CASE WHEN di.mrp>0 THEN di.mrp ELSE di.unit_price END,di.mrp>0,di.gst_percentage,d.hsn_code,
          'MEDICINE:'||d.id,NEW.quantity_dispensed
          INTO STRICT target,patient,actor,label,price,inclusive,tax,hsn,code,qty
        FROM public.prescription_items i JOIN public.prescriptions p
          ON (p.hospital_id,p.id)=(i.hospital_id,i.prescription_id)
        JOIN public.drug_inventory di ON di.id=NEW.drug_inventory_id AND di.hospital_id=i.hospital_id
        JOIN public.drugs d ON (d.hospital_id,d.id)=(di.hospital_id,di.drug_id)
        WHERE i.id=NEW.prescription_item_id AND i.hospital_id=hid;
        candidates := ARRAY[code,'MEDICINE'];
        code := 'MEDICINE'; kind := 'MEDICINE'; dept := 'PHARMACY';
    ELSE
        target := NEW.encounter_id;
        IF TG_TABLE_NAME='clinical_notes' THEN
            IF NEW.is_amendment OR NEW.note_type::text NOT IN ('SOAP','PROGRESS')
              OR NOT EXISTS (SELECT FROM public.users WHERE hospital_id=hid AND id=NEW.author_id AND role::text='DOCTOR')
              THEN RETURN NEW; END IF;
            actor := NEW.author_id;
            candidates := ARRAY['WARD_ROUND'];
            kind := 'CONSULTATION'; dept := 'IPD'; label := 'Ward round';
        ELSE
            patient := NEW.patient_id; actor := NEW.ordered_by;
            IF TG_TABLE_NAME='lab_orders' THEN
                SELECT t.price,t.name,'LAB:'||t.code INTO STRICT price,label,code
                  FROM public.lab_tests t WHERE t.id=NEW.test_id AND t.hospital_id=hid;
                candidates := ARRAY[upper(code)]; kind := 'LAB_TEST'; dept := 'LAB';
            ELSE
                code := 'RADIOLOGY:'||NEW.modality::text;
                candidates := ARRAY[code||':'||upper(trim(NEW.body_part)),code];
                kind := 'RADIOLOGY'; dept := 'RADIOLOGY'; label := NEW.modality::text||' study';
            END IF;
        END IF;
    END IF;
    SELECT * INTO STRICT visit FROM public.encounters WHERE hospital_id=hid AND id=target AND NOT is_deleted FOR UPDATE;
    IF patient IS NOT NULL AND visit.patient_id<>patient THEN
        RAISE EXCEPTION 'Patient does not match the encounter' USING ERRCODE='23514';
    END IF;
    IF EXISTS (SELECT 1 FROM public.bill_items WHERE hospital_id=hid AND ipd_source=TG_TABLE_NAME AND reference_id=NEW.id)
        THEN RETURN NEW; END IF;
    SELECT a.id INTO admission FROM public.admissions a JOIN public.ipd_cases c
      ON (c.hospital_id,c.admission_id)=(a.hospital_id,a.id)
      WHERE a.hospital_id=hid AND a.status='ADMITTED' AND a.encounter_id=target AND NOT a.is_deleted;
    IF dept='IPD' AND admission IS NULL THEN RETURN NEW; END IF;
    IF actor IS NULL THEN
        actor := nullif(current_setting('app.current_user_id',true),'')::uuid;
    END IF;
    SELECT service_code,unit_price,gst_percentage,hsn_sac_code INTO tariff FROM public.service_tariffs
      WHERE hospital_id=hid AND is_active AND service_code=ANY(candidates)
      ORDER BY array_position(candidates,service_code) LIMIT 1;
    IF dept IN ('OPD','RADIOLOGY','IPD') THEN
        price := coalesce(tariff.unit_price,(SELECT t.price FROM public.ipd_charge_tariffs t
             WHERE admission IS NOT NULL AND t.hospital_id=hid AND t.charge_code=coalesce(code,candidates[1])));
    END IF;
    IF dept='PHARMACY' AND tax IS NULL AND tariff.gst_percentage IS NULL THEN price := NULL; END IF;
    IF admission IS NULL THEN
        SELECT id INTO ledger FROM public.bills WHERE hospital_id=hid AND encounter_id=target
          AND patient_id=visit.patient_id AND NOT is_deleted AND payment_status IN ('PENDING','PARTIAL')
          AND bill_type<>'IPD' AND rcm_legacy_total IS NULL ORDER BY created_at,id LIMIT 1 FOR UPDATE;
        IF ledger IS NULL THEN
            ledger := gen_random_uuid();
            INSERT INTO public.bills(id,bill_number,reference_id,encounter_id,patient_id,bill_type,created_by)
                VALUES(ledger,'BILL-'||ledger,NEW.id,target,visit.patient_id,dept::public.bill_type_enum,actor);
        END IF;
    END IF;
    PERFORM public.rcm_post_service_charge(ledger,admission,TG_TABLE_NAME,NEW.id,
        coalesce(code,tariff.service_code,candidates[cardinality(candidates)]),kind,dept,label,price,qty,
        coalesce(tariff.gst_percentage,tax,0),coalesce(tariff.hsn_sac_code,hsn),inclusive,0,actor);
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS rcm_post_consultation ON public.encounters;
CREATE TRIGGER rcm_post_consultation AFTER UPDATE OF status ON public.encounters FOR EACH ROW
    WHEN (NEW.encounter_type='OPD' AND NEW.status='COMPLETED' AND OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION public.ipd_post_ancillary();

-- Snapshot pre-RCM receivables once so accepting a payment cannot silently reprice
-- historical invoices whose totals may reflect legacy rounding or manual discounts.
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conname='rcm_legacy_total_nonnegative'
        AND conrelid='public.bills'::regclass) THEN
        UPDATE public.bills b SET rcm_legacy_total=greatest(b.total_amount,0)
        WHERE NOT EXISTS (SELECT FROM public.ipd_cases c WHERE c.bill_id=b.id);
        ALTER TABLE public.bills ADD CONSTRAINT rcm_legacy_total_nonnegative
            CHECK (rcm_legacy_total IS NULL OR rcm_legacy_total >= 0);
    END IF;
END $$;

REVOKE ALL ON FUNCTION public.rcm_next_document(text), public.rcm_protect_history(),
    public.rcm_audit_charge(uuid,uuid), public.rcm_refresh_bill(uuid),
    public.rcm_post_service_charge(uuid,uuid,text,uuid,text,public.bill_item_type_enum,text,text,numeric,integer,numeric,text,boolean,numeric,uuid)
    FROM PUBLIC, anon, authenticated, service_role;
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
        REVOKE DELETE,TRUNCATE ON public.bills,public.bill_items FROM hms_runtime;
        REVOKE UPDATE,DELETE,TRUNCATE ON public.payments FROM hms_runtime;
        GRANT SELECT,INSERT,UPDATE ON public.service_tariffs TO hms_runtime;
        GRANT SELECT,INSERT ON public.bill_refunds TO hms_runtime;
        GRANT EXECUTE ON FUNCTION public.rcm_next_document(text), public.rcm_audit_charge(uuid,uuid),
            public.rcm_refresh_bill(uuid),
            public.rcm_post_service_charge(uuid,uuid,text,uuid,text,public.bill_item_type_enum,text,text,numeric,integer,numeric,text,boolean,numeric,uuid)
            TO hms_runtime;
    END IF;
END $$;
COMMIT;
