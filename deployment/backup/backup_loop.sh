#!/bin/sh
set -eu
: "${RETENTION_DAYS:=14}"

# Delete complete old backup sets only. Deleting files one by one can leave a
# half-deleted set if the timestamps cross a day boundary.
cleanup_old_backups() {
  for manifest in /backups/SHA256-*.txt; do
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
      "/backups/database-${stamp}.sql.gz.enc" \
      "/backups/database-${stamp}.sql.gz.enc.hmac" \
      "/backups/documents-${stamp}.tar.gz.enc" \
      "/backups/documents-${stamp}.tar.gz.enc.hmac" \
      "/backups/exports-${stamp}.tar.gz.enc" \
      "/backups/exports-${stamp}.tar.gz.enc.hmac" \
      "/backups/systems-${stamp}.tar.gz.enc" \
      "/backups/systems-${stamp}.tar.gz.enc.hmac" \
      "/backups/accounting-inbox-${stamp}.tar.gz.enc" \
      "/backups/accounting-inbox-${stamp}.tar.gz.enc.hmac" \
      "/backups/SHA256-${stamp}.txt"
    rm -f \
      /backups/tenants/tenant-*-"${stamp}.sql.gz.enc" \
      /backups/tenants/tenant-*-"${stamp}.sql.gz.enc.hmac"
  done
}

while true; do
  /usr/local/bin/backup_once.sh
  cleanup_old_backups
  sleep 86400
done
