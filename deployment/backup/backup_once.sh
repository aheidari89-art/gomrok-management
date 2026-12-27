#!/bin/sh
set -eu
umask 077
: "${POSTGRES_HOST:=db}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"
: "${BACKUPS_DIR:=/backups}"
: "${BACKUP_OFFSITE_DIR:=/offsite}"
: "${DOCUMENTS_DIR:=/documents}"
: "${EXPORTS_DIR:=/exports}"
: "${SYSTEMS_DIR:=/systems}"
: "${ACCOUNTING_INBOX_DIR:=/accounting_inbox}"
mkdir -p "$BACKUPS_DIR" "$BACKUPS_DIR/tenants" "$BACKUP_OFFSITE_DIR" "$BACKUP_OFFSITE_DIR/tenants" \
  "$DOCUMENTS_DIR" "$EXPORTS_DIR" "$SYSTEMS_DIR" "$ACCOUNTING_INBOX_DIR"
primary_real="$(cd "$BACKUPS_DIR" && pwd -P)"
offsite_real="$(cd "$BACKUP_OFFSITE_DIR" && pwd -P)"
if [ "$primary_real" = "$offsite_real" ]; then
  echo "BACKUP_OFFSITE_DIR must be a different folder from BACKUPS_DIR" >&2
  exit 1
fi
export PGPASSWORD="$POSTGRES_PASSWORD"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
tmpdir="$(mktemp -d /tmp/gomrok-backup.XXXXXX)"
stage=""
offstage=""
cleanup() {
  rm -rf "$tmpdir"
  if [ -n "$stage" ]; then rm -rf "$stage"; fi
  if [ -n "$offstage" ]; then rm -rf "$offstage"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Build the complete backup in a staging folder. Files move to the live folders only after
# every dump, archive and checksum succeeds and the offsite copy exists; manifests move last.
stage="$(mktemp -d "$BACKUPS_DIR/.staging.XXXXXX")"
offstage="$(mktemp -d "$BACKUP_OFFSITE_DIR/.staging.XXXXXX")"
mkdir -p "$stage/tenants" "$offstage/tenants"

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

tar -czf "$tmpdir/documents-${stamp}.tar.gz" -C "$DOCUMENTS_DIR" .
encrypt_file "$tmpdir/documents-${stamp}.tar.gz" "$stage/documents-${stamp}.tar.gz.enc"
rm -f "$tmpdir/documents-${stamp}.tar.gz"

tar -czf "$tmpdir/exports-${stamp}.tar.gz" -C "$EXPORTS_DIR" .
encrypt_file "$tmpdir/exports-${stamp}.tar.gz" "$stage/exports-${stamp}.tar.gz.enc"
rm -f "$tmpdir/exports-${stamp}.tar.gz"

tar -czf "$tmpdir/systems-${stamp}.tar.gz" -C "$SYSTEMS_DIR" .
encrypt_file "$tmpdir/systems-${stamp}.tar.gz" "$stage/systems-${stamp}.tar.gz.enc"
rm -f "$tmpdir/systems-${stamp}.tar.gz"

tar -czf "$tmpdir/accounting-inbox-${stamp}.tar.gz" -C "$ACCOUNTING_INBOX_DIR" .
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
  for file in tenants/tenant-*"${stamp}.sql.gz.enc"; do
    if [ -e "$file" ]; then sha256sum "$file"; fi
  done
) > "$stage/SHA256-${stamp}.txt"

# Copy the complete encrypted set to the separate storage first. If this copy fails, no
# manifest is published and the backup command fails so an operator notices.
cp -R "$stage/." "$offstage/"

publish_set() {
  from="$1"; to="$2"
  for file in "$from"/*.enc "$from"/*.hmac; do
    if [ -e "$file" ]; then mv "$file" "$to/"; fi
  done
  for file in "$from"/tenants/*; do
    if [ -e "$file" ]; then mv "$file" "$to/tenants/"; fi
  done
  mv "$from/SHA256-${stamp}.txt" "$to/"
}

publish_set "$offstage" "$BACKUP_OFFSITE_DIR"
publish_set "$stage" "$BACKUPS_DIR"
echo "Encrypted and authenticated backup completed: ${stamp} (primary: ${BACKUPS_DIR}, offsite: ${BACKUP_OFFSITE_DIR})"
