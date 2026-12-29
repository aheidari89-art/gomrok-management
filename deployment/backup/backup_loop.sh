#!/bin/sh
set -eu
: "${RETENTION_DAYS:=14}"
: "${BACKUPS_DIR:=/backups}"
: "${BACKUP_OFFSITE_DIR:=/offsite}"

# Delete complete old backup sets only. Deleting files one by one can leave a
# half-deleted set if the timestamps cross a day boundary. Both the primary and
# the separate offsite folder follow the same retention rule.
cleanup_folder() {
  target="$1"
  for manifest in "$target"/SHA256-*.txt; do
    [ -f "$manifest" ] || continue
    if [ -z "$(find "$manifest" -mtime "+${RETENTION_DAYS}")" ]; then
      continue
    fi
    stamp="${manifest##*/SHA256-}"
    stamp="${stamp%.txt}"
    case "$stamp" in
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
      *) continue ;;
    esac
    rm -f \
      "$target/database-${stamp}.sql.gz.enc" \
      "$target/database-${stamp}.sql.gz.enc.hmac" \
      "$target/documents-${stamp}.tar.gz.enc" \
      "$target/documents-${stamp}.tar.gz.enc.hmac" \
      "$target/exports-${stamp}.tar.gz.enc" \
      "$target/exports-${stamp}.tar.gz.enc.hmac" \
      "$target/systems-${stamp}.tar.gz.enc" \
      "$target/systems-${stamp}.tar.gz.enc.hmac" \
      "$target/accounting-inbox-${stamp}.tar.gz.enc" \
      "$target/accounting-inbox-${stamp}.tar.gz.enc.hmac" \
      "$target/SHA256-${stamp}.txt"
    rm -f \
      "$target"/tenants/tenant-*"${stamp}.sql.gz.enc" \
      "$target"/tenants/tenant-*"${stamp}.sql.gz.enc.hmac"
  done
}

cleanup_old_backups() {
  cleanup_folder "$BACKUPS_DIR"
  cleanup_folder "$BACKUP_OFFSITE_DIR"
}

while true; do
  /usr/local/bin/backup_once.sh
  cleanup_old_backups
  sleep 86400
done
