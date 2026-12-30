BEGIN;
SET LOCAL lock_timeout='3s';
ALTER TABLE public.ipd_advances ADD COLUMN IF NOT EXISTS receipt_cipher text;
COMMIT;
