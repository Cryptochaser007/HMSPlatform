#!/usr/bin/env bash
# Run from the release root with a private volume mounted at /backup.
set -euo pipefail
umask 077
tag=v1.0.0-demo
: "${PILOT_REF:?verified Pilot reference required}" "${PGHOST:?}" "${PGUSER:?}" "${PGPASSWORD:?}"
[[ "$(printf %s "$PILOT_REF" | sha256sum | cut -d' ' -f1)" == d60124df803b642cb8341c23cd5683f010e0dee731434926f3678d5cae1901b3 ]]
[[ "$PGHOST" == "db.$PILOT_REF.supabase.co" || ( "$PGHOST" == *.pooler.supabase.com && "$PGUSER" == *."$PILOT_REF" ) ]]
[[ "$PGDATABASE" == postgres && "$PGPORT" == 5432 ]]
export PGSSLMODE=require PGCONNECT_TIMEOUT=15
out="${BACKUP_DIR:-/backup}/${tag}-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 "$out"
# Supabase owns the managed schemas. Keep all application data, policies and grants.
pg_dump --format=custom --compress=9 --role=postgres --schema=public --no-owner --file="$out/hms.dump"
pg_restore --list "$out/hms.dump" >"$out/contents.txt"
for t in patients hospitals audit_logs bills; do
  grep -q "TABLE DATA public $t " "$out/contents.txt"
done
pg_restore --file=/dev/null "$out/hms.dump"
for src in .env.example backend/.env.example; do
  sed -nE 's/^([A-Za-z_][A-Za-z_0-9]*)=.*/\1=/p' "$src" >"$out/$(dirname "$src" | sed s/^\\.$/root/)-settings.example"
done
cp backend/requirements.txt frontend/package-lock.json "$out/"
printf '%s\n' "$tag" 'service=hms-pilot' 'web=nginx' 'database=PostgreSQL 17 public schema' >"$out/manifest"
cd "$out"
sha256sum hms.dump contents.txt manifest *.example requirements.txt package-lock.json > SHA256SUMS
sha256sum -c SHA256SUMS
if [[ -n "${PILOT_S3_URI:-}" ]]; then
  [[ "$PILOT_S3_URI" == s3://* ]]
  aws s3 cp . "$PILOT_S3_URI/${out##*/}/" --recursive --sse AES256 --only-show-errors
elif [[ -n "${PILOT_OCI_BUCKET:-}" ]]; then
  oci os object bulk-upload -bn "$PILOT_OCI_BUCKET" --src-dir . --object-prefix "${out##*/}/"
fi
printf 'Archive %s/hms.dump\n' "$out"
echo 'Restore to a new isolated PG17 database with roles and public.pg_trgm installed, from this directory:'
echo 'sha256sum -c SHA256SUMS && grep -v " SCHEMA - public " contents.txt >restore.list && pg_restore -L restore.list --exit-on-error --single-transaction --no-owner --dbname="${EMPTY_TEST_DSN:?}" hms.dump'
echo 'Application rollback on Pilot: sudo /opt/hms-pilot/rollback/v1.0.0-demo/rollback.sh'
