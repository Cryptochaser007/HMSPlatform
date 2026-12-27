BEGIN;
SET LOCAL lock_timeout = '3s';
-- Existing forced tenant RLS applies to these metadata fields.
ALTER TABLE public.staff_directory
    ADD COLUMN IF NOT EXISTS archived_at timestamptz,
    ADD COLUMN IF NOT EXISTS archived_by uuid,
    ADD COLUMN IF NOT EXISTS separation_date date,
    ADD COLUMN IF NOT EXISTS archive_reason varchar(64),
    ADD COLUMN IF NOT EXISTS deactivation_reason varchar(64);
COMMIT;
