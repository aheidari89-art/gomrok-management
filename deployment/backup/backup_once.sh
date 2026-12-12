#!/bin/sh
set -eu
: "${POSTGRES_HOST:=db}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"
mkdir -p /backups /documents /exports
export PGPASSWORD="$POSTGRES_PASSWORD"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
tmpdir="$(mktemp -d /tmp/gomrok-backup.XXXXXX)"
cleanup() { rm -rf "$tmpdir"; }
trap cleanup EXIT INT TERM

pg_dump --host "$POSTGRES_HOST" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --no-owner --no-privileges | gzip -9 > "$tmpdir/database-${stamp}.sql.gz"
tar -czf "$tmpdir/documents-${stamp}.tar.gz" -C /documents .
tar -czf "$tmpdir/exports-${stamp}.tar.gz" -C /exports .

for item in database documents exports; do
  source_file="$tmpdir/${item}-${stamp}.tar.gz"
  [ "$item" = "database" ] && source_file="$tmpdir/${item}-${stamp}.sql.gz"
  target="/backups/${item}-${stamp}.tar.gz.enc"
  [ "$item" = "database" ] && target="/backups/${item}-${stamp}.sql.gz.enc"
  openssl enc -aes-256-cbc -pbkdf2 -salt -in "$source_file" -out "$target" -pass env:BACKUP_ENCRYPTION_KEY
  openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$target" | awk '{print $NF}' > "${target}.hmac"
done

cd /backups
sha256sum "database-${stamp}.sql.gz.enc" "documents-${stamp}.tar.gz.enc" "exports-${stamp}.tar.gz.enc" > "SHA256-${stamp}.txt"
echo "Encrypted and authenticated backup completed: ${stamp}"
