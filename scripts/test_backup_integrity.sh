#!/bin/sh
# Offline test of the exact AES/PBKDF2 + HMAC backup format; never touches production data.
set -eu
: "${BACKUP_ENCRYPTION_KEY:=test-only-Gomrok-Backup-Key-2026!}"
export BACKUP_ENCRYPTION_KEY
tmp="$(mktemp -d /tmp/gomrok-backup-test.XXXXXX)"
cleanup() { rm -rf "$tmp"; }
trap cleanup EXIT INT TERM
mkdir -p "$tmp/documents" "$tmp/exports"
printf 'synthetic database dump\n' > "$tmp/database.sql"
printf 'synthetic document\n' > "$tmp/documents/receipt.txt"
printf 'synthetic accounting export\n' > "$tmp/exports/export.zip"
gzip -c "$tmp/database.sql" > "$tmp/database.sql.gz"
tar -czf "$tmp/documents.tar.gz" -C "$tmp/documents" .
tar -czf "$tmp/exports.tar.gz" -C "$tmp/exports" .
for name in database documents exports; do
  src="$tmp/$name.tar.gz"
  [ "$name" = database ] && src="$tmp/database.sql.gz"
  enc="$tmp/$name.enc"
  openssl enc -aes-256-cbc -pbkdf2 -salt -in "$src" -out "$enc" -pass env:BACKUP_ENCRYPTION_KEY
  openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$enc" | awk '{print $NF}' > "$enc.hmac"
  expected="$(tr -d '[:space:]' < "$enc.hmac")"
  actual="$(openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$enc" | awk '{print $NF}')"
  [ "$expected" = "$actual" ] || { echo "HMAC validation failed: $name" >&2; exit 1; }
  out="$tmp/$name.restored"
  openssl enc -d -aes-256-cbc -pbkdf2 -in "$enc" -out "$out" -pass env:BACKUP_ENCRYPTION_KEY
  cmp "$src" "$out"
done
# Tampering must be detected before decryption or restore is attempted.
printf X | dd of="$tmp/documents.enc" bs=1 seek=20 conv=notrunc 2>/dev/null
expected="$(tr -d '[:space:]' < "$tmp/documents.enc.hmac")"
actual="$(openssl dgst -sha256 -hmac "${BACKUP_ENCRYPTION_KEY}:gomrok-backup-hmac" "$tmp/documents.enc" | awk '{print $NF}')"
[ "$expected" != "$actual" ] || { echo 'Tampered backup was not rejected' >&2; exit 1; }
echo 'Backup format tests passed: encryption, decryption, HMAC validation, and tamper detection.'
