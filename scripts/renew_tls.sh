#!/usr/bin/env bash
# Renew the Let's Encrypt certificate and reload nginx. Run weekly from cron.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
COMPOSE_FILE="$ROOT/deployment/docker-compose.yml"
CERT_DIR="$ROOT/deployment/certs"
CERTBOT_CONF="$ROOT/deployment/certbot-conf"

read_env() {
  local key="$1" default="${2:-}" line value
  line="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" 2>/dev/null | tail -n 1 || true)"
  value="${line#*=}"
  value="${value%$'\r'}"
  value="${value%\"}"; value="${value#\"}"
  value="${value%\'}"; value="${value#\'}"
  printf '%s' "${value:-$default}"
}

[[ -f "$ENV_FILE" ]] || { echo "[ERROR] .env پیدا نشد." >&2; exit 1; }
DOMAIN="$(read_env DOMAIN)"
[[ -n "$DOMAIN" && "$DOMAIN" != *CHANGE_ME* ]] || { echo "[ERROR] DOMAIN در .env تنظیم نشده است." >&2; exit 1; }
LIVE_DIR="$CERTBOT_CONF/live/$DOMAIN"
[[ -d "$LIVE_DIR" ]] || { echo "[ERROR] گواهی $DOMAIN وجود ندارد؛ ابتدا scripts/setup_tls.sh را اجرا کنید." >&2; exit 1; }

COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
if ! "${COMPOSE[@]}" run --rm -e DOMAIN="$DOMAIN" --entrypoint sh certbot -c \
    'certbot renew --quiet && cp -L "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" /certs/fullchain.pem && cp -L "/etc/letsencrypt/live/$DOMAIN/privkey.pem" /certs/privkey.pem && chmod 644 /certs/fullchain.pem && chmod 600 /certs/privkey.pem'; then
  echo "[ERROR] تمدید گواهی ناموفق بود." >&2
  exit 1
fi

if "${COMPOSE[@]}" ps --status running --services 2>/dev/null | grep -qx web; then
  "${COMPOSE[@]}" exec -T web nginx -s reload
  echo "گواهی TLS تمدید و nginx بارگذاری مجدد شد."
else
  echo "گواهی TLS به‌روزرسانی شد؛ web در حال اجرا نبود."
fi
