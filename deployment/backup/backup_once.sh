#!/bin/sh
set -eu
umask 077
: "${POSTGRES_HOST:=db}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"
mkdir -p /backups /backups/tenants /documents /exports /systems
export PGPASSWORD="$POSTGRES_PASSWORD"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
tmpdir="$(mktemp -d /tmp/gomrok-backup.XXXXXX)"
cleanup() { rm -rf "$tmpdir"; }
trap cleanup EXIT INT TERM

encrypt_file() {
  source_file="$1"; target="$2"
  openssl enc -aes-256-cbc -pbkdf2 -salt -in "$source_file" -out "$target" -pass env:BACKUP_ENCRYPTION_KEY
  openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$target" | awk '{print $NF}' > "${target}.hmac"
}

# Dump to a file first, so a failed pg_dump stops the backup (sh has no pipefail).
pg_dump --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --no-owner --no-privileges > "$tmpdir/database.sql"
gzip -9 -c "$tmpdir/database.sql" > "$tmpdir/database-${stamp}.sql.gz"
rm -f "$tmpdir/database.sql"
tar -czf "$tmpdir/documents-${stamp}.tar.gz" -C /documents .
tar -czf "$tmpdir/exports-${stamp}.tar.gz" -C /exports .
tar -czf "$tmpdir/systems-${stamp}.tar.gz" -C /systems .

encrypt_file "$tmpdir/database-${stamp}.sql.gz" "/backups/database-${stamp}.sql.gz.enc"
encrypt_file "$tmpdir/documents-${stamp}.tar.gz" "/backups/documents-${stamp}.tar.gz.enc"
encrypt_file "$tmpdir/exports-${stamp}.tar.gz" "/backups/exports-${stamp}.tar.gz.enc"
encrypt_file "$tmpdir/systems-${stamp}.tar.gz" "/backups/systems-${stamp}.tar.gz.enc"

# Every extra system has its own PostgreSQL database: <main database prefix>_<slug>.
# The first 22 characters are always part of that name (slug is at most 40 characters).
prefix="$(printf '%s' "$POSTGRES_DB" | cut -c1-22)"
psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v ON_ERROR_STOP=1 -v base_db="$POSTGRES_DB" -v db_prefix="$prefix" -At \
  -c "SELECT datname FROM pg_database WHERE datistemplate = false AND datname NOT IN ('postgres', :'base_db') AND starts_with(datname, :'db_prefix') ORDER BY datname" \
  > "$tmpdir/tenant-databases.txt"
: > "$tmpdir/tenant-files.txt"
while IFS= read -r tenant_db; do
  [ -n "$tenant_db" ] || continue
  case "$tenant_db" in
    *[!A-Za-z0-9_-]*)
      echo "Skipping database with unsupported name: $tenant_db" >&2
      continue
      ;;
  esac
  pg_dump --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$tenant_db" --no-owner --no-privileges > "$tmpdir/tenant-${tenant_db}.sql"
  gzip -9 -c "$tmpdir/tenant-${tenant_db}.sql" > "$tmpdir/tenant-${tenant_db}-${stamp}.sql.gz"
  rm -f "$tmpdir/tenant-${tenant_db}.sql"
  encrypt_file "$tmpdir/tenant-${tenant_db}-${stamp}.sql.gz" "/backups/tenants/tenant-${tenant_db}-${stamp}.sql.gz.enc"
  printf '%s\n' "tenants/tenant-${tenant_db}-${stamp}.sql.gz.enc" >> "$tmpdir/tenant-files.txt"
done < "$tmpdir/tenant-databases.txt"

cd /backups
{
  sha256sum "database-${stamp}.sql.gz.enc" "documents-${stamp}.tar.gz.enc" "exports-${stamp}.tar.gz.enc" "systems-${stamp}.tar.gz.enc"
  while IFS= read -r item; do
    if [ -n "$item" ]; then sha256sum "$item"; fi
  done < "$tmpdir/tenant-files.txt"
} > "SHA256-${stamp}.txt"
echo "Encrypted and authenticated backup completed: ${stamp}"
