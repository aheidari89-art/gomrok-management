#!/bin/sh
set -eu
: "${RETENTION_DAYS:=14}"
while true; do
  /usr/local/bin/backup_once.sh
  find /backups -type f -mtime "+${RETENTION_DAYS}" -delete
  sleep 86400
done
