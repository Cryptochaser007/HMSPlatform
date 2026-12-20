BEGIN;

ALTER TABLE public.clinical_notes ADD COLUMN IF NOT EXISTS finalized_at timestamptz;
ALTER TABLE public.payments ADD COLUMN IF NOT EXISTS idempotency_digest varchar(64);
ALTER TABLE public.hospitals ADD COLUMN IF NOT EXISTS upi_vpa varchar(128);
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname='hms_runtime') THEN
        GRANT UPDATE (upi_vpa) ON public.hospitals TO hms_runtime;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.hms_protect_finalized_note() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF OLD.finalized_at IS NOT NULL THEN
        RAISE EXCEPTION 'Finalized notes are immutable; create an amendment'
            USING ERRCODE='23514';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS hms_protect_finalized_note ON public.clinical_notes;
CREATE TRIGGER hms_protect_finalized_note BEFORE UPDATE OR DELETE ON public.clinical_notes
FOR EACH ROW EXECUTE FUNCTION public.hms_protect_finalized_note();

CREATE OR REPLACE FUNCTION public.hms_protect_paid_bill_items() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE parent public.bills%ROWTYPE;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF (NEW.hospital_id, NEW.bill_id) IS DISTINCT FROM (OLD.hospital_id, OLD.bill_id) THEN
            RAISE EXCEPTION 'Invoice lines cannot be moved between bills' USING ERRCODE='23514';
        END IF;
    END IF;
    SELECT * INTO STRICT parent FROM public.bills
        WHERE (hospital_id,id)=(OLD.hospital_id,OLD.bill_id) FOR UPDATE;
    IF parent.payment_status IN ('PAID','REFUNDED') OR EXISTS (
        SELECT FROM public.bill_refunds r
        WHERE (r.hospital_id,r.bill_id)=(parent.hospital_id,parent.id)
    ) THEN
        RAISE EXCEPTION 'Settled invoice lines are immutable' USING ERRCODE='23514';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS hms_protect_paid_bill_items ON public.bill_items;
CREATE TRIGGER hms_protect_paid_bill_items BEFORE UPDATE OR DELETE ON public.bill_items
FOR EACH ROW EXECUTE FUNCTION public.hms_protect_paid_bill_items();

COMMIT;
