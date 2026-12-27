#!/usr/bin/env bash
# Renew the Let's Encrypt certificate and reload nginx. Run weekly from cron.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$SCRIPT_DIR/tls_common.sh"

require_env_file
require_secrets

DOMAIN="$(normalize_domain "$(read_env DOMAIN)")"
if placeholder_domain "$DOMAIN"; then
  fail "DOMAIN در .env هنوز نمونه است."
fi
if ! valid_domain "$DOMAIN"; then
  fail "DOMAIN در .env معتبر نیست."
fi
if [[ ! -d "$CERTBOT_CONF/live/$DOMAIN" ]]; then
  fail "گواهی $DOMAIN وجود ندارد؛ ابتدا scripts/setup_tls.sh را اجرا کنید."
fi
if [[ ! -f "$CERTBOT_CONF/renewal/$DOMAIN.conf" ]]; then
  fail "تنظیمات تمدید خودکار برای $DOMAIN پیدا نشد؛ scripts/setup_tls.sh را دوباره اجرا کنید."
fi

if ! run_certbot 'certbot renew --quiet --non-interactive --cert-name "$DOMAIN"'; then
  fail "تمدید گواهی ناموفق بود."
fi

if "${COMPOSE[@]}" ps --status running --services 2>/dev/null | grep -qx web; then
  reload_nginx
  echo "گواهی TLS تمدید و nginx بارگذاری مجدد شد."
else
  echo "گواهی TLS به‌روزرسانی شد؛ web در حال اجرا نبود."
fi
