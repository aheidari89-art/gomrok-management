#!/bin/sh
set -eu
: "${POSTGRES_HOST:=db}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"
if [ "$#" -ne 1 ]; then
  echo "Usage: restore_backup.sh YYYYMMDDTHHMMSSZ" >&2
  exit 2
fi
stamp="$1"
case "$stamp" in *[!0-9TZ]*|'') echo "Invalid backup timestamp" >&2; exit 2 ;; esac
export PGPASSWORD="$POSTGRES_PASSWORD"
tmpdir="$(mktemp -d /tmp/gomrok-restore.XXXXXX)"
cleanup() { rm -rf "$tmpdir"; }
trap cleanup EXIT INT TERM

verify_and_decrypt() {
  encrypted="$1"; output="$2"
  [ -f "$encrypted" ] || { echo "Missing backup: $encrypted" >&2; exit 1; }
  [ -f "${encrypted}.hmac" ] || { echo "Missing authentication tag: ${encrypted}.hmac" >&2; exit 1; }
  expected="$(tr -d '[:space:]' < "${encrypted}.hmac")"
  actual="$(openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$encrypted" | awk '{print $NF}')"
  [ "$expected" = "$actual" ] || { echo "Authentication failed: $encrypted" >&2; exit 1; }
  openssl enc -d -aes-256-cbc -pbkdf2 -in "$encrypted" -out "$output" -pass env:BACKUP_ENCRYPTION_KEY
}

# Phase 1: verify every file before touching any live schema or folder.
verify_and_decrypt "/backups/database-${stamp}.sql.gz.enc" "$tmpdir/database.sql.gz"
verify_and_decrypt "/backups/documents-${stamp}.tar.gz.enc" "$tmpdir/documents.tar.gz"
verify_and_decrypt "/backups/exports-${stamp}.tar.gz.enc" "$tmpdir/exports.tar.gz"
gzip -t "$tmpdir/database.sql.gz" "$tmpdir/documents.tar.gz" "$tmpdir/exports.tar.gz"
tar -tzf "$tmpdir/documents.tar.gz" >/dev/null
tar -tzf "$tmpdir/exports.tar.gz" >/dev/null

has_systems=0
if [ -f "/backups/systems-${stamp}.tar.gz.enc" ]; then
  verify_and_decrypt "/backups/systems-${stamp}.tar.gz.enc" "$tmpdir/systems.tar.gz"
  gzip -t "$tmpdir/systems.tar.gz"
  tar -tzf "$tmpdir/systems.tar.gz" >/dev/null
  has_systems=1
fi

: > "$tmpdir/tenant-files.txt"
if [ -d /backups/tenants ]; then
  find /backups/tenants -maxdepth 1 -type f -name "tenant-*-${stamp}.sql.gz.enc" | sort > "$tmpdir/tenant-files.txt"
fi
while IFS= read -r encrypted; do
  [ -n "$encrypted" ] || continue
  filename="$(basename "$encrypted")"
  tenant_db="${filename#tenant-}"
  tenant_db="${tenant_db%-${stamp}.sql.gz.enc}"
  case "$tenant_db" in
    ''|*[!A-Za-z0-9_-]*) echo "Invalid tenant backup file name: $filename" >&2; exit 1 ;;
  esac
  verify_and_decrypt "$encrypted" "$tmpdir/tenant-${tenant_db}.sql.gz"
  gzip -t "$tmpdir/tenant-${tenant_db}.sql.gz"
done < "$tmpdir/tenant-files.txt"

# Phase 2: replace live data. All backups are confirmed valid before this point.
echo "Stopping writes is mandatory. Database public schema will be replaced."
psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
gzip -dc "$tmpdir/database.sql.gz" | psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1

while IFS= read -r encrypted; do
  [ -n "$encrypted" ] || continue
  filename="$(basename "$encrypted")"
  tenant_db="${filename#tenant-}"
  tenant_db="${tenant_db%-${stamp}.sql.gz.enc}"
  exists="$(psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname postgres -At -c "SELECT 1 FROM pg_database WHERE datname = '${tenant_db}'")"
  if [ "$exists" != "1" ]; then
    psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"${tenant_db}\""
  fi
  psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$tenant_db" -v ON_ERROR_STOP=1 -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
  gzip -dc "$tmpdir/tenant-${tenant_db}.sql.gz" | psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$tenant_db" -v ON_ERROR_STOP=1
done < "$tmpdir/tenant-files.txt"

find /documents -mindepth 1 -maxdepth 1 -exec rm -rf {} +
find /exports -mindepth 1 -maxdepth 1 -exec rm -rf {} +
tar -xzf "$tmpdir/documents.tar.gz" -C /documents
tar -xzf "$tmpdir/exports.tar.gz" -C /exports
if [ "$has_systems" = "1" ]; then
  mkdir -p /systems
  find /systems -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  tar -xzf "$tmpdir/systems.tar.gz" -C /systems
else
  echo "This backup has no systems archive (older format); /systems was left unchanged."
fi
echo "Restore finished. Validate database, tenant databases, attachments and accounting archive hashes before restarting API."
