-- No sentinel phone values. Existing encrypted numbers and lookup hashes are unchanged.
ALTER TABLE public.patients ALTER COLUMN phone DROP NOT NULL;
