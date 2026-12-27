#!/bin/sh
set -eu
umask 077
: "${POSTGRES_HOST:=db}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"
mkdir -p /backups /backups/tenants /documents /exports /systems /accounting_inbox
export PGPASSWORD="$POSTGRES_PASSWORD"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
tmpdir="$(mktemp -d /tmp/gomrok-backup.XXXXXX)"
stage=""
cleanup() {
  rm -rf "$tmpdir"
  if [ -n "$stage" ]; then rm -rf "$stage"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Build the complete backup in a staging folder. Files move to /backups only after
# every dump, archive and checksum succeeds; the manifest moves last.
stage="$(mktemp -d /backups/.staging.XXXXXX)"
mkdir -p "$stage/tenants"

encrypt_file() {
  source_file="$1"; target="$2"
  openssl enc -aes-256-cbc -pbkdf2 -salt -in "$source_file" -out "$target" -pass env:BACKUP_ENCRYPTION_KEY
  digest="$(openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$target")"
  printf '%s\n' "${digest##* }" > "${target}.hmac"
}

# Dump and gzip one database. Dumping to a file first stops the backup on failure
# (POSIX sh has no pipefail), and the database name is never put into a shell string.
dump_database() {
  database="$1"; target="$2"
  pg_dump --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$database" --no-owner --no-privileges > "$tmpdir/database.sql"
  gzip -9 -c "$tmpdir/database.sql" > "$target"
  rm -f "$tmpdir/database.sql"
}

dump_database "$POSTGRES_DB" "$tmpdir/database-${stamp}.sql.gz"
encrypt_file "$tmpdir/database-${stamp}.sql.gz" "$stage/database-${stamp}.sql.gz.enc"
rm -f "$tmpdir/database-${stamp}.sql.gz"

tar -czf "$tmpdir/documents-${stamp}.tar.gz" -C /documents .
encrypt_file "$tmpdir/documents-${stamp}.tar.gz" "$stage/documents-${stamp}.tar.gz.enc"
rm -f "$tmpdir/documents-${stamp}.tar.gz"

tar -czf "$tmpdir/exports-${stamp}.tar.gz" -C /exports .
encrypt_file "$tmpdir/exports-${stamp}.tar.gz" "$stage/exports-${stamp}.tar.gz.enc"
rm -f "$tmpdir/exports-${stamp}.tar.gz"

tar -czf "$tmpdir/systems-${stamp}.tar.gz" -C /systems .
encrypt_file "$tmpdir/systems-${stamp}.tar.gz" "$stage/systems-${stamp}.tar.gz.enc"
rm -f "$tmpdir/systems-${stamp}.tar.gz"

tar -czf "$tmpdir/accounting-inbox-${stamp}.tar.gz" -C /accounting_inbox .
encrypt_file "$tmpdir/accounting-inbox-${stamp}.tar.gz" "$stage/accounting-inbox-${stamp}.tar.gz.enc"
rm -f "$tmpdir/accounting-inbox-${stamp}.tar.gz"

# Every extra system has its own PostgreSQL database: <main database prefix>_<slug>.
# The first 22 characters are always part of that name (slug is at most 40 characters).
prefix="$(printf '%s' "$POSTGRES_DB" | cut -c1-22)"
# psql interpolates -v variables only in commands read from stdin, not with -c.
psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v ON_ERROR_STOP=1 -v base_db="$POSTGRES_DB" -v db_prefix="$prefix" -At \
  > "$tmpdir/tenant-databases.txt" <<'SQL'
SELECT datname FROM pg_database
WHERE datistemplate = false AND datname NOT IN ('postgres', :'base_db')
  AND starts_with(datname, :'db_prefix')
ORDER BY datname;
SQL
while IFS= read -r tenant_db; do
  [ -n "$tenant_db" ] || continue
  case "$tenant_db" in
    *[!A-Za-z0-9_-]*)
      echo "Skipping database with unsupported name: $tenant_db" >&2
      continue
      ;;
  esac
  dump_database "$tenant_db" "$tmpdir/tenant-${tenant_db}.sql.gz"
  encrypt_file "$tmpdir/tenant-${tenant_db}.sql.gz" "$stage/tenants/tenant-${tenant_db}-${stamp}.sql.gz.enc"
  rm -f "$tmpdir/tenant-${tenant_db}.sql.gz"
done < "$tmpdir/tenant-databases.txt"

(
  cd "$stage"
  sha256sum \
    "database-${stamp}.sql.gz.enc" \
    "documents-${stamp}.tar.gz.enc" \
    "exports-${stamp}.tar.gz.enc" \
    "systems-${stamp}.tar.gz.enc" \
    "accounting-inbox-${stamp}.tar.gz.enc"
  for file in tenants/tenant-*-"${stamp}.sql.gz.enc"; do
    if [ -e "$file" ]; then sha256sum "$file"; fi
  done
) > "$stage/SHA256-${stamp}.txt"

for file in "$stage"/*.enc "$stage"/*.hmac; do
  if [ -e "$file" ]; then mv "$file" /backups/; fi
done
for file in "$stage"/tenants/*; do
  if [ -e "$file" ]; then mv "$file" /backups/tenants/; fi
done
mv "$stage/SHA256-${stamp}.txt" /backups/
echo "Encrypted and authenticated backup completed: ${stamp}"
