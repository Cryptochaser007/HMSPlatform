BEGIN;
SET LOCAL lock_timeout='3s';
ALTER TYPE public.payment_method_enum ADD VALUE IF NOT EXISTS 'ADVANCE';
CREATE TABLE IF NOT EXISTS public.ipd_advance_movements (
 hospital_id uuid NOT NULL DEFAULT public.hms_current_hospital_id(),
 request_id uuid NOT NULL,
 advance_id uuid NOT NULL,
 actor_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind IN ('APPLY','REFUND')),
 amount numeric(12,2) NOT NULL CHECK(amount>0 AND amount<100000000),
 recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
 document_number text NOT NULL,
 reason_cipher text,
 PRIMARY KEY(hospital_id,request_id),
 UNIQUE(hospital_id,document_number),
 FOREIGN KEY(hospital_id,advance_id) REFERENCES public.ipd_advances(hospital_id,request_id),
 FOREIGN KEY(hospital_id,actor_id) REFERENCES public.users(hospital_id,id)
);
CREATE INDEX IF NOT EXISTS advance_ledger ON public.ipd_advance_movements(hospital_id,advance_id);
ALTER TABLE public.ipd_advance_movements ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.ipd_advance_movements FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS movement_scope ON public.ipd_advance_movements;
CREATE POLICY movement_scope ON public.ipd_advance_movements TO hms_runtime
 USING(hospital_id=public.hms_current_hospital_id()) WITH CHECK(hospital_id=public.hms_current_hospital_id());
REVOKE ALL ON public.ipd_advance_movements FROM PUBLIC,anon,authenticated,service_role,hms_runtime;
GRANT SELECT,INSERT ON public.ipd_advance_movements TO hms_runtime;
COMMIT;
