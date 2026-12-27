#!/bin/sh
set -eu
umask 077
: "${POSTGRES_HOST:=db}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"
: "${BACKUPS_DIR:=/backups}"
: "${DOCUMENTS_DIR:=/documents}"
: "${EXPORTS_DIR:=/exports}"
: "${SYSTEMS_DIR:=/systems}"
: "${ACCOUNTING_INBOX_DIR:=/accounting_inbox}"
if [ "$#" -ne 1 ]; then
  echo "Usage: restore_backup.sh YYYYMMDDTHHMMSSZ" >&2
  exit 2
fi
stamp="$1"
case "$stamp" in
  [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
  *) echo "Invalid backup timestamp (expected YYYYMMDDTHHMMSSZ): $stamp" >&2; exit 2 ;;
esac
export PGPASSWORD="$POSTGRES_PASSWORD"
tmpdir="$(mktemp -d /tmp/gomrok-restore.XXXXXX)"
cleanup() { rm -rf "$tmpdir"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

verify_and_decrypt() {
  encrypted="$1"; output="$2"
  [ -f "$encrypted" ] || { echo "Missing backup: $encrypted" >&2; exit 1; }
  [ -f "${encrypted}.hmac" ] || { echo "Missing authentication tag: ${encrypted}.hmac" >&2; exit 1; }
  expected="$(tr -d '[:space:]' < "${encrypted}.hmac")"
  if ! digest="$(openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$encrypted")"; then
    echo "Cannot authenticate backup: $encrypted" >&2
    exit 1
  fi
  actual="${digest##* }"
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    echo "Authentication failed: $encrypted" >&2
    exit 1
  fi
  openssl enc -d -aes-256-cbc -pbkdf2 -in "$encrypted" -out "$output" -pass env:BACKUP_ENCRYPTION_KEY
}

verify_tar() {
  verify_and_decrypt "$1" "$2"
  gzip -t "$2"
  tar -tzf "$2" >/dev/null
}

restore_database() {
  database="$1"; dump_gz="$2"
  # Reset and load in one transaction, so a failed load leaves the previous schema.
  printf '%s\n' 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;' > "$tmpdir/restore.sql"
  gzip -dc "$dump_gz" >> "$tmpdir/restore.sql"
  psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$database" \
    -v ON_ERROR_STOP=1 --single-transaction -f "$tmpdir/restore.sql"
  rm -f "$tmpdir/restore.sql"
}

# Phase 1: verify the complete backup before touching any live schema or folder.
manifest="$BACKUPS_DIR/SHA256-${stamp}.txt"
[ -f "$manifest" ] || { echo "Missing backup manifest: $manifest (backup is incomplete)" >&2; exit 1; }
if ! (cd "$BACKUPS_DIR" && tr -d '\r' < "$manifest" | sha256sum -c - >/dev/null); then
  echo "Checksum verification failed for backup: ${stamp}" >&2
  exit 1
fi

verify_and_decrypt "$BACKUPS_DIR/database-${stamp}.sql.gz.enc" "$tmpdir/database.sql.gz"
gzip -t "$tmpdir/database.sql.gz"
verify_tar "$BACKUPS_DIR/documents-${stamp}.tar.gz.enc" "$tmpdir/documents.tar.gz"
verify_tar "$BACKUPS_DIR/exports-${stamp}.tar.gz.enc" "$tmpdir/exports.tar.gz"

has_systems=0
if [ -f "$BACKUPS_DIR/systems-${stamp}.tar.gz.enc" ]; then
  verify_tar "$BACKUPS_DIR/systems-${stamp}.tar.gz.enc" "$tmpdir/systems.tar.gz"
  has_systems=1
fi

has_accounting=0
if [ -f "$BACKUPS_DIR/accounting-inbox-${stamp}.tar.gz.enc" ]; then
  verify_tar "$BACKUPS_DIR/accounting-inbox-${stamp}.tar.gz.enc" "$tmpdir/accounting-inbox.tar.gz"
  has_accounting=1
fi

: > "$tmpdir/tenant-databases.txt"
if [ -d "$BACKUPS_DIR/tenants" ]; then
  find "$BACKUPS_DIR/tenants" -maxdepth 1 -type f -name "tenant-*-${stamp}.sql.gz.enc" | sort > "$tmpdir/tenant-files.txt"
else
  : > "$tmpdir/tenant-files.txt"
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
  printf '%s\n' "$tenant_db" >> "$tmpdir/tenant-databases.txt"
done < "$tmpdir/tenant-files.txt"

# Phase 2: replace live data. All backups are confirmed valid before this point.
echo "Stopping writes is mandatory. Database public schema will be replaced."
restore_database "$POSTGRES_DB" "$tmpdir/database.sql.gz"

while IFS= read -r tenant_db; do
  [ -n "$tenant_db" ] || continue
  exists="$(psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname postgres -v ON_ERROR_STOP=1 -At \
    -c "SELECT 1 FROM pg_database WHERE datname = '${tenant_db}'")"
  exists="$(printf '%s' "$exists" | tr -d '[:space:]')"
  if [ "$exists" != "1" ]; then
    psql --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname postgres -v ON_ERROR_STOP=1 \
      -c "CREATE DATABASE \"${tenant_db}\""
  fi
  restore_database "$tenant_db" "$tmpdir/tenant-${tenant_db}.sql.gz"
done < "$tmpdir/tenant-databases.txt"

mkdir -p "$DOCUMENTS_DIR" "$EXPORTS_DIR"
find "$DOCUMENTS_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
find "$EXPORTS_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
tar -xzf "$tmpdir/documents.tar.gz" -C "$DOCUMENTS_DIR"
tar -xzf "$tmpdir/exports.tar.gz" -C "$EXPORTS_DIR"
if [ "$has_systems" = "1" ]; then
  mkdir -p "$SYSTEMS_DIR"
  find "$SYSTEMS_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  tar -xzf "$tmpdir/systems.tar.gz" -C "$SYSTEMS_DIR"
else
  echo "This backup has no systems archive (older format); $SYSTEMS_DIR was left unchanged."
fi
if [ "$has_accounting" = "1" ]; then
  mkdir -p "$ACCOUNTING_INBOX_DIR"
  find "$ACCOUNTING_INBOX_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  tar -xzf "$tmpdir/accounting-inbox.tar.gz" -C "$ACCOUNTING_INBOX_DIR"
else
  echo "This backup has no accounting inbox archive (older format); $ACCOUNTING_INBOX_DIR was left unchanged."
fi
echo "Restore finished. Validate database, tenant databases, attachments, accounting inbox and accounting archive hashes before restarting API."
