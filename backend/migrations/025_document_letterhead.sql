-- Inherit existing hospitals RLS. No changes to patient or financial records.
ALTER TABLE public.hospitals ADD COLUMN IF NOT EXISTS document_header bytea;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'hms_runtime') THEN
        GRANT SELECT (document_header), UPDATE (document_header) ON public.hospitals TO hms_runtime;
    END IF;
END $$;
