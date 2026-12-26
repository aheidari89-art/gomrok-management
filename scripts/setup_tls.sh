#!/usr/bin/env bash
# Issue the first Let's Encrypt certificate for DOMAIN and switch nginx to it.
# Run on the Linux VPS from the repository root after editing .env:
#   bash scripts/setup_tls.sh gomrok.example.com admin@example.com
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
COMPOSE_FILE="$ROOT/deployment/docker-compose.yml"
CERT_DIR="$ROOT/deployment/certs"
CERTBOT_CONF="$ROOT/deployment/certbot-conf"
CERTBOT_WWW="$ROOT/deployment/certbot-www"

read_env() {
  local key="$1" default="${2:-}" line value
  line="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" 2>/dev/null | tail -n 1 || true)"
  value="${line#*=}"
  value="${value%$'\r'}"
  value="${value%\"}"; value="${value#\"}"
  value="${value%\'}"; value="${value#\'}"
  printf '%s' "${value:-$default}"
}

fail() { echo "[ERROR] $*" >&2; exit 1; }

[[ -f "$ENV_FILE" ]] || fail "فایل .env پیدا نشد. ابتدا .env.example را به .env کپی و مقادیر را کامل کنید."
command -v docker >/dev/null 2>&1 || fail "Docker نصب نیست."
command -v openssl >/dev/null 2>&1 || fail "openssl نصب نیست."

for key in POSTGRES_PASSWORD JWT_SECRET_KEY BACKUP_ENCRYPTION_KEY BOOTSTRAP_ADMIN_PASSWORD; do
  value="$(read_env "$key")"
  if [[ -z "$value" || "$value" == *CHANGE_ME* ]]; then
    fail "مقدار $key را در .env وارد کنید (نباید شامل CHANGE_ME باشد)."
  fi
done

DOMAIN="${1:-$(read_env DOMAIN)}"
EMAIL="${2:-$(read_env CERTBOT_EMAIL)}"
[[ -n "$DOMAIN" ]] || fail "دامنه را بدهید: bash scripts/setup_tls.sh your-domain.ir admin@your-domain.ir"
[[ -n "$EMAIL" ]] || fail "ایمیل Certbot را بدهید یا CERTBOT_EMAIL را در .env تنظیم کنید."
[[ "$DOMAIN" != *CHANGE_ME* && "$DOMAIN" != *example.com && "$DOMAIN" != localhost ]] \
  || fail "DOMAIN در .env هنوز نمونه است؛ دامنه واقعی خود را وارد کنید."
[[ "$EMAIL" != *CHANGE_ME* && "$EMAIL" != *example.com && "$EMAIL" == *@* ]] || fail "CERTBOT_EMAIL معتبر نیست."
[[ "$DOMAIN" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || fail "نام دامنه معتبر نیست: $DOMAIN"

COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")
mkdir -p "$CERT_DIR" "$CERTBOT_WWW" "$CERTBOT_CONF"

# nginx needs a certificate file to start. A temporary self-signed one lets it answer
# the HTTP-01 challenge; Certbot replaces it in the next step.
if [[ ! -s "$CERT_DIR/fullchain.pem" || ! -s "$CERT_DIR/privkey.pem" ]]; then
  echo "ایجاد گواهی موقت برای شروع nginx..."
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$DOMAIN" \
    -keyout "$CERT_DIR/privkey.pem" -out "$CERT_DIR/fullchain.pem" >/dev/null 2>&1
  chmod 600 "$CERT_DIR/privkey.pem"
fi

echo "راه‌اندازی سرویس‌ها..."
"${COMPOSE[@]}" up -d db api web

echo "دریافت گواهی Let's Encrypt برای $DOMAIN ..."
# Certbot writes its private key as root (mode 600) inside the container. Copy the live
# files to /certs from the same container, so the host user does not need read access
# to the certbot archive; nginx (master runs as root) can read them from deployment/certs.
if ! "${COMPOSE[@]}" run --rm -e DOMAIN="$DOMAIN" -e CERTBOT_EMAIL="$EMAIL" --entrypoint sh certbot -c \
    'certbot certonly --webroot --webroot-path /var/www/certbot --cert-name "$DOMAIN" -d "$DOMAIN" --email "$CERTBOT_EMAIL" --agree-tos --no-eff-email --non-interactive && cp -L "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" /certs/fullchain.pem && cp -L "/etc/letsencrypt/live/$DOMAIN/privkey.pem" /certs/privkey.pem && chmod 644 /certs/fullchain.pem && chmod 600 /certs/privkey.pem'; then
  echo "[ERROR] دریافت گواهی ناموفق بود. DNS دامنه را به IP سرور بررسی کنید و پورت 80 باید از اینترنت باز باشد." >&2
  exit 1
fi

[[ -s "$CERT_DIR/fullchain.pem" && -s "$CERT_DIR/privkey.pem" ]] || fail "فایل گواهی در $CERT_DIR پیدا نشد."
"${COMPOSE[@]}" exec -T web nginx -s reload

echo "گواهی TLS فعال شد: https://$DOMAIN"
echo "برای تمدید خودکار، این خط را به crontab کاربر root اضافه کنید:"
echo "17 3 * * 1 cd $ROOT && bash scripts/renew_tls.sh >> /var/log/gomrok-tls.log 2>&1"
