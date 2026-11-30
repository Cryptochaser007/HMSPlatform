BEGIN;

-- Block cutover if a hospital would lose its only working administrator.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.users demo
        WHERE lower(trim(demo.email)) LIKE '%@hms.local' AND demo.is_active
          AND NOT demo.is_deleted AND demo.role::text IN ('SUPER_ADMIN', 'HOSPITAL_ADMIN')
          AND NOT EXISTS (
              SELECT 1 FROM public.users admin
              WHERE admin.hospital_id = demo.hospital_id AND admin.is_active AND NOT admin.is_deleted
                AND admin.role::text IN ('HOSPITAL_ADMIN','SUPER_ADMIN')
                AND lower(trim(admin.email)) NOT LIKE '%@hms.local'
          )
    ) THEN
        RAISE EXCEPTION 'Verify a private administrator for the affected hospital before retiring demo accounts';
    END IF;
END $$;

-- Retain clinical author IDs and disable the original credentials even for older builds.
UPDATE public.users
   SET is_active = false, tokens_valid_after = clock_timestamp(),
       hashed_password = '!retired:' || gen_random_uuid()::text, updated_at = now()
 WHERE lower(trim(email)) LIKE '%@hms.local'
   AND (is_active OR hashed_password NOT LIKE '!retired:%');

COMMIT;
