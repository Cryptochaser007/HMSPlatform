BEGIN;

-- Existing hospital-owned entries keep their owner. Only catalog imports are global.
ALTER TABLE public.drugs
    ALTER COLUMN hospital_id DROP NOT NULL,
    ADD COLUMN IF NOT EXISTS snomed_ct_code varchar(32),
    ADD COLUMN IF NOT EXISTS substance_name varchar(255),
    ADD COLUMN IF NOT EXISTS route_of_administration varchar(100),
    ADD COLUMN IF NOT EXISTS dose_form varchar(255),
    ADD COLUMN IF NOT EXISTS cdci_type varchar(20) NOT NULL DEFAULT 'BRAND'
        CHECK (cdci_type IN ('BRAND','GENERIC','SUBSTANCE')),
    ADD COLUMN IF NOT EXISTS is_hospital_formulary boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX IF NOT EXISTS uq_drugs_snomed_ct_code ON public.drugs(snomed_ct_code);
ALTER TABLE public.prescription_items ADD COLUMN IF NOT EXISTS snomed_ct_code varchar(32);

DO $$
DECLARE extension_schema text;
DECLARE field text;
BEGIN
    SELECT n.nspname INTO STRICT extension_schema
    FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='pg_trgm';
    FOREACH field IN ARRAY ARRAY['name','generic_name','substance_name'] LOOP
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON public.drugs USING gin (%I %I.gin_trgm_ops)',
            'idx_drugs_' || replace(field,'_name','') || '_trgm',field,extension_schema);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON public.drugs (lower(%I) text_pattern_ops)',
            'idx_drugs_' || replace(field,'_name','') || '_prefix',field);
    END LOOP;
END $$;
CREATE INDEX IF NOT EXISTS idx_rx_inventory_live ON public.drug_inventory(hospital_id,drug_id,expiry_date)
    WHERE quantity_in_stock>0 AND NOT is_deleted;

DROP POLICY IF EXISTS tenant_isolation ON public.drugs;
DROP POLICY IF EXISTS rx_visible_drugs ON public.drugs;
CREATE POLICY rx_visible_drugs ON public.drugs FOR SELECT
    USING (public.hms_current_hospital_id() IS NOT NULL AND
           (hospital_id IS NULL OR hospital_id=public.hms_current_hospital_id()));
DROP POLICY IF EXISTS rx_insert_local_drugs ON public.drugs;
CREATE POLICY rx_insert_local_drugs ON public.drugs FOR INSERT
    WITH CHECK (hospital_id=public.hms_current_hospital_id() AND snomed_ct_code IS NULL);
DROP POLICY IF EXISTS rx_update_local_drugs ON public.drugs;
CREATE POLICY rx_update_local_drugs ON public.drugs FOR UPDATE
    USING (hospital_id=public.hms_current_hospital_id())
    WITH CHECK (hospital_id=public.hms_current_hospital_id() AND snomed_ct_code IS NULL);
DROP POLICY IF EXISTS rx_delete_local_drugs ON public.drugs;
CREATE POLICY rx_delete_local_drugs ON public.drugs FOR DELETE
    USING (hospital_id=public.hms_current_hospital_id());

-- Trigram operators are not leakproof. A bounded lookup with explicit ownership
-- can use their indexes while the runtime still uses RLS for direct table access.
CREATE OR REPLACE FUNCTION public.rx_catalog_candidates(q text) RETURNS TABLE(id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,extensions,pg_temp SET row_security=off
SET plan_cache_mode=force_custom_plan
AS $$
DECLARE hid constant uuid := public.hms_current_hospital_id();
DECLARE escaped text := replace(replace(replace(q,'!','!!'),'%','!%'),'_','!_');
DECLARE contains_pattern text := '%'||escaped||'%';
DECLARE prefix_pattern text := escaped||'%';
DECLARE fuzzy_prefix text := replace(replace(replace(left(q,3),'!','!!'),'%','!%'),'_','!_')||'%';
DECLARE found_ids uuid[];
BEGIN
    IF hid IS NULL OR char_length(q) NOT BETWEEN 2 AND 100 THEN RETURN; END IF;
    IF q ~ '^[0-9]{6,18}$' THEN
        RETURN QUERY SELECT d.id FROM public.drugs d
            WHERE d.snomed_ct_code=q AND (d.hospital_id IS NULL OR d.hospital_id=hid)
              AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE';
        RETURN;
    END IF;
    IF char_length(q)<=3 THEN
        RETURN QUERY SELECT d.id FROM public.drugs d
            WHERE (d.hospital_id IS NULL OR d.hospital_id=hid)
              AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE'
              AND (lower(d.name) LIKE prefix_pattern ESCAPE '!'
                OR lower(d.generic_name) LIKE prefix_pattern ESCAPE '!'
                OR lower(d.substance_name) LIKE prefix_pattern ESCAPE '!')
            ORDER BY (d.is_hospital_formulary OR d.hospital_id IS NOT NULL) DESC,
                lower(d.name) LIKE prefix_pattern ESCAPE '!' DESC,d.name,d.id LIMIT 160;
        IF FOUND OR char_length(q)=2 THEN RETURN; END IF;
    END IF;
    SELECT array_agg(candidate.id) INTO found_ids FROM (
        SELECT d.id FROM public.drugs d
        WHERE (d.hospital_id IS NULL OR d.hospital_id=hid)
          AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE'
          AND (d.name ILIKE contains_pattern ESCAPE '!' OR d.generic_name ILIKE contains_pattern ESCAPE '!'
            OR d.substance_name ILIKE contains_pattern ESCAPE '!')
        ORDER BY (d.is_hospital_formulary OR d.hospital_id IS NOT NULL) DESC,
            greatest(similarity(d.name,q),similarity(d.generic_name,q),similarity(d.substance_name,q)) DESC,
            lower(d.name) LIKE prefix_pattern ESCAPE '!' DESC,d.name,d.id LIMIT 160
    ) candidate;
    IF coalesce(cardinality(found_ids),0)>0 THEN
        RETURN QUERY SELECT unnest(found_ids);
        RETURN;
    END IF;
    RETURN QUERY WITH near AS MATERIALIZED (
        SELECT d.* FROM public.drugs d
        WHERE (d.hospital_id IS NULL OR d.hospital_id=hid)
          AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE'
          AND (lower(d.name) LIKE fuzzy_prefix ESCAPE '!'
            OR lower(d.generic_name) LIKE fuzzy_prefix ESCAPE '!'
            OR lower(d.substance_name) LIKE fuzzy_prefix ESCAPE '!')
    )
    SELECT d.id FROM near d WHERE d.name % q OR d.generic_name % q OR d.substance_name % q
    ORDER BY (d.is_hospital_formulary OR d.hospital_id IS NOT NULL) DESC,
        greatest(similarity(d.name,q),similarity(d.generic_name,q),similarity(d.substance_name,q)) DESC,
        d.name,d.id LIMIT 160;
    IF FOUND THEN RETURN; END IF;
    RETURN QUERY SELECT d.id FROM public.drugs d
        WHERE (d.hospital_id IS NULL OR d.hospital_id=hid)
          AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE'
          AND (d.name % q OR d.generic_name % q OR d.substance_name % q)
        ORDER BY (d.is_hospital_formulary OR d.hospital_id IS NOT NULL) DESC,
            greatest(similarity(d.name,q),similarity(d.generic_name,q),similarity(d.substance_name,q)) DESC,
            lower(d.name) LIKE prefix_pattern ESCAPE '!' DESC,d.name,d.id LIMIT 160;
END $$;
REVOKE ALL ON FUNCTION public.rx_catalog_candidates(text) FROM PUBLIC,anon,authenticated,service_role;

CREATE TABLE IF NOT EXISTS public.diagnosis_rx_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_id uuid REFERENCES public.hospitals(id) DEFAULT public.hms_current_hospital_id(),
    doctor_id uuid,
    icd10_code varchar(20) NOT NULL,
    diagnosis_name varchar(255) NOT NULL,
    drug_id uuid NOT NULL REFERENCES public.drugs(id),
    default_dosage varchar(100) NOT NULL,
    default_frequency varchar(100) NOT NULL,
    default_duration_days integer NOT NULL CHECK (default_duration_days BETWEEN 1 AND 365),
    route varchar(50) NOT NULL DEFAULT 'Oral',
    instructions text,
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (hospital_id IS NOT NULL OR doctor_id IS NULL),
    FOREIGN KEY (hospital_id,doctor_id) REFERENCES public.users(hospital_id,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rx_template_scope_drug
    ON public.diagnosis_rx_templates(hospital_id,doctor_id,icd10_code,drug_id) NULLS NOT DISTINCT;
CREATE INDEX IF NOT EXISTS idx_rx_template_diagnosis ON public.diagnosis_rx_templates(icd10_code,hospital_id,doctor_id);
ALTER TABLE public.diagnosis_rx_templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.diagnosis_rx_templates FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rx_read_templates ON public.diagnosis_rx_templates;
CREATE POLICY rx_read_templates ON public.diagnosis_rx_templates FOR SELECT USING (
    (hospital_id IS NULL AND public.hms_current_hospital_id() IS NOT NULL) OR (hospital_id=public.hms_current_hospital_id() AND (
        doctor_id IS NULL OR doctor_id=nullif(current_setting('app.current_user_id',true),'')::uuid))
);
DROP POLICY IF EXISTS rx_write_templates ON public.diagnosis_rx_templates;
CREATE POLICY rx_write_templates ON public.diagnosis_rx_templates FOR ALL
    USING (hospital_id=public.hms_current_hospital_id() AND (
        doctor_id=nullif(current_setting('app.current_user_id',true),'')::uuid OR (
            doctor_id IS NULL AND EXISTS (
                SELECT 1 FROM public.users u WHERE u.hospital_id=diagnosis_rx_templates.hospital_id
                AND u.id=nullif(current_setting('app.current_user_id',true),'')::uuid
                AND u.role='HOSPITAL_ADMIN' AND u.is_active AND NOT u.is_deleted))))
    WITH CHECK (hospital_id=public.hms_current_hospital_id() AND (
        doctor_id=nullif(current_setting('app.current_user_id',true),'')::uuid OR (
            doctor_id IS NULL AND EXISTS (
                SELECT 1 FROM public.users u WHERE u.hospital_id=diagnosis_rx_templates.hospital_id
                AND u.id=nullif(current_setting('app.current_user_id',true),'')::uuid
                AND u.role='HOSPITAL_ADMIN' AND u.is_active AND NOT u.is_deleted))));
REVOKE ALL ON public.diagnosis_rx_templates FROM PUBLIC, anon, authenticated, service_role;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='hms_runtime') THEN
        GRANT SELECT,INSERT,UPDATE ON public.diagnosis_rx_templates TO hms_runtime;
        GRANT EXECUTE ON FUNCTION public.rx_catalog_candidates(text) TO hms_runtime;
    END IF;
END $$;

-- A global reference or a drug owned by the row's hospital is valid.
CREATE OR REPLACE FUNCTION public.rx_visible_drug_reference() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF NEW.drug_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.drugs d WHERE d.id=NEW.drug_id
        AND (d.hospital_id IS NULL OR d.hospital_id=NEW.hospital_id)
        AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE'
    ) THEN
        RAISE EXCEPTION 'Medicine is unavailable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS rx_visible_inventory_drug ON public.drug_inventory;
CREATE TRIGGER rx_visible_inventory_drug BEFORE INSERT OR UPDATE OF drug_id,hospital_id ON public.drug_inventory
    FOR EACH ROW EXECUTE FUNCTION public.rx_visible_drug_reference();
DROP TRIGGER IF EXISTS rx_visible_template_drug ON public.diagnosis_rx_templates;
CREATE TRIGGER rx_visible_template_drug BEFORE INSERT OR UPDATE OF drug_id,hospital_id ON public.diagnosis_rx_templates
    FOR EACH ROW EXECUTE FUNCTION public.rx_visible_drug_reference();

CREATE OR REPLACE FUNCTION public.rx_snapshot_prescription_code() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE product_code varchar(32);
BEGIN
    IF TG_OP='UPDATE' AND NEW.drug_id IS NOT DISTINCT FROM OLD.drug_id
        AND NEW.hospital_id IS NOT DISTINCT FROM OLD.hospital_id THEN
        NEW.snomed_ct_code := OLD.snomed_ct_code;
        RETURN NEW;
    END IF;
    IF NEW.drug_id IS NULL THEN
        NEW.snomed_ct_code := CASE WHEN TG_OP='UPDATE' AND NEW.hospital_id IS NOT DISTINCT FROM OLD.hospital_id
            THEN OLD.snomed_ct_code ELSE NULL END;
        RETURN NEW;
    END IF;
    SELECT d.snomed_ct_code INTO product_code FROM public.drugs d
      WHERE d.id=NEW.drug_id AND (d.hospital_id IS NULL OR d.hospital_id=NEW.hospital_id)
        AND d.is_active AND NOT d.is_deleted AND d.cdci_type<>'SUBSTANCE';
    IF NOT FOUND THEN RAISE EXCEPTION 'Medicine is unavailable' USING ERRCODE='23514'; END IF;
    NEW.snomed_ct_code := product_code;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS rx_snapshot_code ON public.prescription_items;
CREATE TRIGGER rx_snapshot_code BEFORE INSERT OR UPDATE OF drug_id,hospital_id,snomed_ct_code
    ON public.prescription_items FOR EACH ROW EXECUTE FUNCTION public.rx_snapshot_prescription_code();
REVOKE ALL ON FUNCTION public.rx_visible_drug_reference(),public.rx_snapshot_prescription_code() FROM PUBLIC;

-- Keep the original single-column foreign keys and their delete semantics.
-- Scoped triggers allow a global product or a product owned by the same hospital.
DO $$
DECLARE link record;
BEGIN
    FOR link IN
        SELECT conrelid::regclass AS target,conname
        FROM pg_constraint
        WHERE contype='f' AND confrelid='public.drugs'::regclass
          AND conrelid IN ('public.drug_inventory'::regclass,'public.prescription_items'::regclass)
          AND array_length(conkey,1)=2
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint fk
            WHERE fk.contype='f' AND fk.conrelid=link.target
              AND fk.confrelid='public.drugs'::regclass AND array_length(fk.conkey,1)=1) THEN
            RAISE EXCEPTION 'Missing the original drug reference on %',link.target;
        END IF;
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I',link.target,link.conname);
    END LOOP;
END $$;

-- These are review starters. A release carries medicine identifiers, not dosing guidance.
CREATE OR REPLACE FUNCTION public.rx_seed_starter_templates() RETURNS void
LANGUAGE sql SET search_path=pg_catalog,public AS $$
    INSERT INTO public.diagnosis_rx_templates(hospital_id,doctor_id,icd10_code,diagnosis_name,drug_id,
        default_dosage,default_frequency,default_duration_days,route,is_active)
    SELECT NULL,NULL,s.code,s.diagnosis,d.id,'','',1,'Oral',false
    FROM (VALUES
        ('J06.9','Acute upper respiratory infection','322236009'),
        ('I10','Essential hypertension','783049000'),
        ('E11.9','Type 2 diabetes mellitus','325278007'),
        ('A09','Acute gastroenteritis','1204306003'),
        ('R50.9','Fever','322236009')
    ) AS s(code,diagnosis,concept)
    JOIN public.drugs d ON d.snomed_ct_code=s.concept AND d.hospital_id IS NULL
       AND d.is_active AND NOT d.is_deleted AND d.cdci_type='GENERIC'
    ON CONFLICT(hospital_id,doctor_id,icd10_code,drug_id) DO NOTHING
$$;
REVOKE ALL ON FUNCTION public.rx_seed_starter_templates() FROM PUBLIC,anon,authenticated,service_role;
SELECT public.rx_seed_starter_templates();

-- Keep the existing RCM trigger and extend only the lookup that resolves a dispensed drug.
DO $$
DECLARE original text;
DECLARE legacy_join constant text := 'JOIN public.drugs d ON (d.hospital_id,d.id)=(di.hospital_id,di.drug_id)';
DECLARE global_join constant text := 'JOIN public.drugs d ON d.id=di.drug_id AND (d.hospital_id IS NULL OR d.hospital_id=di.hospital_id)';
BEGIN
    SELECT pg_get_functiondef('public.ipd_post_ancillary()'::regprocedure) INTO original;
    IF strpos(original,legacy_join)>0 THEN
        EXECUTE replace(original,legacy_join,global_join);
    ELSIF strpos(original,global_join)=0 THEN
        RAISE EXCEPTION 'Migration 005 billing ancillary trigger must be installed before migration 008';
    END IF;
END $$;
COMMIT;
