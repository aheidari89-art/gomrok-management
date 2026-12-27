#!/usr/bin/env bash
# Issue the first Let's Encrypt certificate for DOMAIN and switch nginx to it.
# Run on the Linux VPS from the repository root after editing .env:
#   bash scripts/setup_tls.sh gomrok.example.com admin@example.com
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SCRIPT_DIR/tls_common.sh"

require_env_file
require_secrets
command -v openssl >/dev/null 2>&1 || fail "openssl نصب نیست."

ENV_DOMAIN="$(normalize_domain "$(read_env DOMAIN)")"
ENV_EMAIL="$(read_env CERTBOT_EMAIL)"
DOMAIN="$(normalize_domain "${1:-$ENV_DOMAIN}")"
EMAIL="${2:-$ENV_EMAIL}"

if [[ -z "$DOMAIN" ]]; then
  fail "دامنه را بدهید: bash scripts/setup_tls.sh your-domain.ir admin@your-domain.ir"
fi
if placeholder_domain "$DOMAIN"; then
  fail "DOMAIN هنوز نمونه است؛ دامنه واقعی خود را وارد کنید."
fi
if ! valid_domain "$DOMAIN"; then
  fail "نام دامنه معتبر نیست: $DOMAIN"
fi
if [[ -z "$EMAIL" ]]; then
  fail "ایمیل Certbot را بدهید یا CERTBOT_EMAIL را در .env تنظیم کنید."
fi
if placeholder_email "$EMAIL"; then
  fail "CERTBOT_EMAIL هنوز نمونه است؛ ایمیل واقعی خود را وارد کنید."
fi
if ! valid_email "$EMAIL"; then
  fail "CERTBOT_EMAIL معتبر نیست."
fi

if [[ -n "$ENV_DOMAIN" && "$ENV_DOMAIN" != "$DOMAIN" ]]; then
  warn "DOMAIN در .env با دامنه آرگومان یکی نیست؛ برای اجراهای بعدی و تمدید خودکار آن را در .env به‌روز کنید."
fi
if [[ -n "$ENV_EMAIL" && "$ENV_EMAIL" != "$EMAIL" ]]; then
  warn "CERTBOT_EMAIL در .env با ایمیل آرگومان یکی نیست؛ برای اجراهای بعدی آن را در .env به‌روز کنید."
fi

# A domain given as an argument must also reach the nginx container, not only certbot.
export DOMAIN
CORS_VALUE="$(read_env CORS_ORIGINS)"
if [[ ",${CORS_VALUE// /}," != *",https://$DOMAIN,"* ]]; then
  warn "CORS_ORIGINS در .env نشانی https://$DOMAIN را ندارد؛ ورود از مرورگر ممکن است مسدود شود."
fi

mkdir -p "$CERT_DIR" "$CERTBOT_WWW" "$CERTBOT_CONF"

# nginx needs a certificate file to start. A temporary self-signed one lets it answer
# the HTTP-01 challenge; Certbot replaces it in the next step.
if [[ -s "$CERT_DIR/fullchain.pem" && -s "$CERT_DIR/privkey.pem" ]]; then
  :
elif [[ -e "$CERT_DIR/fullchain.pem" || -e "$CERT_DIR/privkey.pem" ]]; then
  fail "فایل‌های fullchain.pem و privkey.pem در $CERT_DIR باید هر دو موجود و غیرخالی باشند."
else
  echo "ایجاد گواهی موقت برای شروع nginx..."
  tmp_key="$CERT_DIR/.privkey.pem.new"
  tmp_cert="$CERT_DIR/.fullchain.pem.new"
  rm -f "$tmp_key" "$tmp_cert"
  if ! openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$DOMAIN" \
      -keyout "$tmp_key" -out "$tmp_cert" >/dev/null 2>&1; then
    rm -f "$tmp_key" "$tmp_cert"
    fail "ساخت گواهی موقت با openssl ناموفق بود."
  fi
  chmod 600 "$tmp_key"
  chmod 644 "$tmp_cert"
  mv "$tmp_cert" "$CERT_DIR/fullchain.pem"
  mv "$tmp_key" "$CERT_DIR/privkey.pem"
fi

echo "راه‌اندازی سرویس‌ها..."
"${COMPOSE[@]}" up -d db api web worker

echo "انتظار برای آماده شدن nginx..."
ready=0
for ((attempt = 1; attempt <= 30; attempt++)); do
  if "${COMPOSE[@]}" exec -T web sh -c 'test -s /var/run/nginx.pid' >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [[ "$ready" != "1" ]]; then
  fail "کانتینر web در ۳۰ ثانیه آماده نشد. لاگ آن را با docker compose logs web بررسی کنید."
fi

echo "دریافت گواهی Let's Encrypt برای $DOMAIN ..."
if ! run_certbot 'certbot certonly --webroot --webroot-path /var/www/certbot --cert-name "$DOMAIN" -d "$DOMAIN" --email "$CERTBOT_EMAIL" --agree-tos --no-eff-email --non-interactive --keep-until-expiring'; then
  fail "دریافت یا نصب گواهی ناموفق بود. DNS دامنه را به IP سرور بررسی کنید و پورت 80 باید از اینترنت باز باشد."
fi

[[ -s "$CERT_DIR/fullchain.pem" && -s "$CERT_DIR/privkey.pem" ]] || fail "فایل گواهی در $CERT_DIR پیدا نشد."
reload_nginx

echo "گواهی TLS فعال شد: https://$DOMAIN"
echo "برای تمدید خودکار، این خط را به crontab کاربر root اضافه کنید:"
printf -v quoted_root '%q' "$ROOT"
echo "17 3 * * 1 cd $quoted_root && bash scripts/renew_tls.sh >> /var/log/gomrok-tls.log 2>&1"
