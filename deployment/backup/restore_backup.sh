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

verify_and_decrypt "/backups/database-${stamp}.sql.gz.enc" "$tmpdir/database.sql.gz"
verify_and_decrypt "/backups/documents-${stamp}.tar.gz.enc" "$tmpdir/documents.tar.gz"
verify_and_decrypt "/backups/exports-${stamp}.tar.gz.enc" "$tmpdir/exports.tar.gz"
gzip -t "$tmpdir/database.sql.gz" "$tmpdir/documents.tar.gz" "$tmpdir/exports.tar.gz"
tar -tzf "$tmpdir/documents.tar.gz" >/dev/null
tar -tzf "$tmpdir/exports.tar.gz" >/dev/null

echo "Stopping writes is mandatory. Database public schema will be replaced."
psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
gzip -dc "$tmpdir/database.sql.gz" | psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1
find /documents -mindepth 1 -maxdepth 1 -exec rm -rf {} +
find /exports -mindepth 1 -maxdepth 1 -exec rm -rf {} +
tar -xzf "$tmpdir/documents.tar.gz" -C /documents
tar -xzf "$tmpdir/exports.tar.gz" -C /exports
echo "Restore finished. Validate database, attachments and accounting archive hashes before restarting API."
