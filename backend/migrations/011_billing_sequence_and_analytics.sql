BEGIN;
SET LOCAL lock_timeout='3s';
ALTER TABLE public.hospitals ADD COLUMN IF NOT EXISTS invoice_prefix varchar(3) NOT NULL DEFAULT 'INV'
 CHECK(invoice_prefix ~ '^[A-Z][A-Z0-9]{0,2}$'),
 ADD COLUMN IF NOT EXISTS receipt_prefix varchar(8) NOT NULL DEFAULT 'RCP'
 CHECK(receipt_prefix ~ '^[A-Z][A-Z0-9]*(-[A-Z0-9]+)*$'),
 ADD COLUMN IF NOT EXISTS invoice_address text,
 ADD COLUMN IF NOT EXISTS invoice_phone varchar(40), ADD COLUMN IF NOT EXISTS invoice_email varchar(254),
 ADD COLUMN IF NOT EXISTS invoice_gstin varchar(15);
CREATE TABLE IF NOT EXISTS public.billing_sequences(
 hospital_id uuid NOT NULL REFERENCES public.hospitals(id),
 doc_type varchar(10) NOT NULL CHECK(doc_type IN ('INV','RCP')),
 seq_date date NOT NULL,
 last_number integer NOT NULL CHECK(last_number>0),
 PRIMARY KEY(hospital_id,doc_type,seq_date)
);
ALTER TABLE public.billing_sequences ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.billing_sequences FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS billing_scope ON public.billing_sequences;
CREATE POLICY billing_scope ON public.billing_sequences
 USING(hospital_id=public.hms_current_hospital_id())
 WITH CHECK(hospital_id=public.hms_current_hospital_id());
CREATE UNIQUE INDEX IF NOT EXISTS hms_invoice_no ON public.bills(hospital_id,bill_number);
CREATE UNIQUE INDEX IF NOT EXISTS hms_receipt_no ON public.payments(hospital_id,receipt_number);
ALTER TABLE public.bills DROP CONSTRAINT IF EXISTS bills_bill_number_key;
ALTER TABLE public.payments DROP CONSTRAINT IF EXISTS payments_receipt_number_key;
CREATE INDEX IF NOT EXISTS hms_bill_dates ON public.bills(hospital_id,created_at) WHERE NOT is_deleted;
CREATE INDEX IF NOT EXISTS hms_receipt_dates ON public.payments(hospital_id,payment_date) WHERE NOT is_deleted;
CREATE INDEX IF NOT EXISTS hms_refund_dates ON public.bill_refunds(hospital_id,refunded_at);
CREATE OR REPLACE FUNCTION public.hms_billing_number(kind text) RETURNS text
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE d date := (statement_timestamp() AT TIME ZONE 'Asia/Kolkata')::date; n integer; prefix text;
BEGIN
 INSERT INTO public.billing_sequences AS s VALUES(public.hms_current_hospital_id(),kind,d,1)
 ON CONFLICT(hospital_id,doc_type,seq_date) DO UPDATE SET last_number=s.last_number+1
 RETURNING last_number INTO n;
 SELECT CASE WHEN kind='INV' THEN invoice_prefix ELSE receipt_prefix END
 INTO STRICT prefix FROM public.hospitals WHERE id=public.hms_current_hospital_id();
 RETURN prefix||'-'||to_char(d,'YYYYMMDD')||'-'||lpad(n::text,greatest(4,length(n::text)),'0');
END $$;
-- Existing ancillary order triggers and older API instances supply legacy numbers.
CREATE OR REPLACE FUNCTION public.hms_number_legacy_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF TG_TABLE_NAME='bills' THEN
   IF NEW.bill_number !~ '^[A-Z][A-Z0-9]{0,2}-[0-9]{8}-[0-9]{4,}$' THEN
     NEW.bill_number:=public.hms_billing_number('INV');
   END IF;
 ELSIF NEW.receipt_number !~ '^[A-Z][A-Z0-9-]{0,7}-[0-9]{8}-[0-9]{4,}$' THEN
   NEW.receipt_number:=public.hms_billing_number('RCP');
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS hms_number_insert ON public.bills;
CREATE TRIGGER hms_number_insert BEFORE INSERT ON public.bills FOR EACH ROW EXECUTE FUNCTION public.hms_number_legacy_insert();
DROP TRIGGER IF EXISTS hms_number_insert ON public.payments;
CREATE TRIGGER hms_number_insert BEFORE INSERT ON public.payments FOR EACH ROW EXECUTE FUNCTION public.hms_number_legacy_insert();
REVOKE ALL ON FUNCTION public.hms_billing_number(text), public.hms_number_legacy_insert() FROM PUBLIC;
REVOKE ALL ON public.billing_sequences FROM PUBLIC;
DO $$ BEGIN
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
 GRANT SELECT,INSERT,UPDATE ON public.billing_sequences TO hms_runtime;
 GRANT EXECUTE ON FUNCTION public.hms_billing_number(text) TO hms_runtime;
 END IF;
END $$;
COMMIT;
