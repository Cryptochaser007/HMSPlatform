BEGIN;
SET LOCAL lock_timeout = '3s';
-- Existing users RLS and hospital-scoped account administration apply.
ALTER TABLE public.users
 ADD COLUMN IF NOT EXISTS desk_collect boolean NOT NULL DEFAULT false,
 ADD COLUMN IF NOT EXISTS desk_print boolean NOT NULL DEFAULT false;
COMMIT;
