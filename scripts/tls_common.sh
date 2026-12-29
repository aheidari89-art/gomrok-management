#!/usr/bin/env bash
# Shared settings and helpers for setup_tls.sh and renew_tls.sh.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
COMPOSE_FILE="$ROOT/deployment/docker-compose.yml"
CERT_DIR="$ROOT/deployment/certs"
CERTBOT_CONF="$ROOT/deployment/certbot-conf"
CERTBOT_WWW="$ROOT/deployment/certbot-www"
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE")

fail() { echo "[ERROR] $*" >&2; exit 1; }
warn() { echo "[WARN] $*" >&2; }

read_env() {
  local key="$1" default="${2:-}" line value
  line="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" 2>/dev/null | tail -n 1 || true)"
  value="${line#*=}"
  value="${value%$'\r'}"
  value="${value%\"}"; value="${value#\"}"
  value="${value%\'}"; value="${value#\'}"
  printf '%s' "${value:-$default}"
}

require_env_file() {
  [[ -f "$ENV_FILE" ]] || fail "فایل .env پیدا نشد. ابتدا .env.example را به .env کپی و مقادیر را کامل کنید."
  command -v docker >/dev/null 2>&1 || fail "Docker نصب نیست."
}

require_secrets() {
  local key value
  for key in POSTGRES_PASSWORD JWT_SECRET_KEY BACKUP_ENCRYPTION_KEY BOOTSTRAP_ADMIN_PASSWORD; do
    value="$(read_env "$key")"
    if [[ -z "$value" || "$value" == *CHANGE_ME* ]]; then
      fail "مقدار $key را در .env وارد کنید (نباید شامل CHANGE_ME باشد)."
    fi
  done
}

normalize_domain() {
  local value="${1,,}"
  printf '%s' "${value%.}"
}

valid_domain() {
  local re='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'
  [[ ${#1} -le 253 && "$1" =~ $re && "${1##*.}" == *[a-z]* ]]
}

placeholder_domain() {
  [[ "$1" == *CHANGE_ME* || "$1" == example.com || "$1" == *.example.com ]]
}

valid_email() {
  local email="$1" domain="${1##*@}"
  domain="${domain,,}"
  [[ "$email" =~ ^[^@[:space:]]+@[^@[:space:]]+$ ]] && valid_domain "$domain"
}

placeholder_email() {
  local domain="${1##*@}"
  domain="${domain,,}"
  [[ "$1" == *CHANGE_ME* || "$domain" == example.com || "$domain" == *.example.com ]]
}

# Certbot writes its private key as root (mode 600), so copying runs inside the same
# container. Both files are copied to temporary names first; the live certificate is
# replaced only after both copies succeed.
run_certbot() {
  local certbot_command="$1" copy_script
  copy_script='
cp -L "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" /certs/.fullchain.pem.new
cp -L "/etc/letsencrypt/live/$DOMAIN/privkey.pem" /certs/.privkey.pem.new
chmod 644 /certs/.fullchain.pem.new
chmod 600 /certs/.privkey.pem.new
mv /certs/.fullchain.pem.new /certs/fullchain.pem
mv /certs/.privkey.pem.new /certs/privkey.pem
'
  "${COMPOSE[@]}" run --rm -e DOMAIN="$DOMAIN" -e CERTBOT_EMAIL="${EMAIL:-}" \
    --entrypoint sh certbot -c "set -eu
$certbot_command
$copy_script"
}

reload_nginx() {
  if ! "${COMPOSE[@]}" exec -T web nginx -t; then
    fail "پیکربندی Nginx یا گواهی جدید معتبر نیست (nginx -t)."
  fi
  "${COMPOSE[@]}" exec -T web nginx -s reload
}
