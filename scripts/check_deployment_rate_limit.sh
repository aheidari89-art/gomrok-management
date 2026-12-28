#!/usr/bin/env bash
# Run the real Docker deployment and check the rate limit per client behind nginx.
#
# Two client containers get different addresses on the internal network, so
# nginx names them in X-Forwarded-For. Each must have its own bucket. A forged
# X-Forwarded-For from an exhausted client must not open a fresh bucket,
# because nginx overwrites that header with the real client address.
#
# Needs Docker with the compose plugin, curl and openssl. Nothing is left behind.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PROJECT=gomrok-ci
NETWORK="${PROJECT}_internal"
CLIENT_A="${PROJECT}-client-a"
CLIENT_B="${PROJECT}-client-b"
LIMIT=2
CERT_DIR="deployment/certs"
CLEAN_ENV="$(mktemp "${TMPDIR:-/tmp}/gomrok-ci-XXXXXX.env")"
OFFSITE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/gomrok-ci-offsite-XXXXXX")"

COMPOSE=(docker compose -p "$PROJECT" --env-file "$CLEAN_ENV" -f deployment/docker-compose.yml)

cleanup() {
  docker rm -f "$CLIENT_A" "$CLIENT_B" >/dev/null 2>&1 || true
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  rm -f "$CLEAN_ENV"
  rm -rf "$OFFSITE_DIR"
  if [[ "${CREATED_CERTS:-0}" == "1" ]]; then
    rm -f "$CERT_DIR/fullchain.pem" "$CERT_DIR/privkey.pem"
  fi
}
trap cleanup EXIT

# 1. Secrets and a small limit, so the check needs only a few requests.
cat > "$CLEAN_ENV" <<EOF
POSTGRES_PASSWORD=ci-only-database-password
JWT_SECRET_KEY=ci-only-secret-key-for-the-deployment-check-0123456789
BACKUP_ENCRYPTION_KEY=ci-only-backup-key-for-deployment-check-0123456789
BACKUP_OFFSITE_PATH=$OFFSITE_DIR
CORS_ORIGINS=https://localhost
RATE_LIMIT_PER_MINUTE=$LIMIT
# Publish nginx on a free port of 127.0.0.1, so a program that already uses 80 or 443
# cannot fail the check with "address already in use".
WEB_HTTP_BIND=127.0.0.1:
WEB_HTTPS_BIND=127.0.0.1:
EOF

# 2. nginx needs a certificate. Do not touch real certificates on a server.
if [[ ! -f "$CERT_DIR/fullchain.pem" || ! -f "$CERT_DIR/privkey.pem" ]]; then
  mkdir -p "$CERT_DIR"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=localhost" \
    -keyout "$CERT_DIR/privkey.pem" -out "$CERT_DIR/fullchain.pem" >/dev/null 2>&1
  CREATED_CERTS=1
fi

echo "starting the deployment"
if ! "${COMPOSE[@]}" up -d --build db api web; then
  echo "FAIL: docker compose could not start db, api and web. See the log above."
  "${COMPOSE[@]}" ps || true
  "${COMPOSE[@]}" logs --tail 40 web || true
  exit 1
fi

HTTPS_ADDRESS="$("${COMPOSE[@]}" port web 443 2>/dev/null | head -n 1)"
HTTPS_PORT="${HTTPS_ADDRESS##*:}"
if [[ -z "$HTTPS_PORT" ]]; then
  echo "FAIL: nginx has no published HTTPS port."
  "${COMPOSE[@]}" ps || true
  exit 1
fi
HTTPS_URL="https://127.0.0.1:$HTTPS_PORT"
echo "nginx is published on $HTTPS_URL"

echo "waiting for the API through nginx"
ready=0
for _ in $(seq 1 90); do
  if curl -ksf -o /dev/null --max-time 3 "$HTTPS_URL/api/health"; then
    ready=1
    break
  fi
  sleep 2
done
if [[ "$ready" != "1" ]]; then
  echo "FAIL: the API did not answer through nginx on $HTTPS_URL."
  "${COMPOSE[@]}" ps || true
  "${COMPOSE[@]}" logs --tail 80 api web || true
  exit 1
fi

# 3. Two clients on the internal network. Keep both alive at the same time,
# because Docker reuses the address of a removed container.
start_client() {
  docker run -d --rm --network "$NETWORK" --name "$1" \
    --entrypoint sh curlimages/curl:8.10.1 -c "sleep 300" >/dev/null
}

client() {
  docker exec "$1" sh -c "$2"
}

start_client "$CLIENT_A"
start_client "$CLIENT_B"

echo "client A: two allowed requests, then a forged header"
first="$(client "$CLIENT_A" "
  for _ in 1 2; do
    curl -sk -o /dev/null -w '%{http_code}\n' https://web/api/health
  done
  curl -sk -o /dev/null -w '%{http_code}\n' -H 'X-Forwarded-For: 198.18.0.99' https://web/api/health
")"

echo "client B: one request"
second="$(client "$CLIENT_B" "curl -sk -o /dev/null -w '%{http_code}\n' https://web/api/health")"

echo "client A returned:"
echo "$first"
echo "client B returned:"
echo "$second"

expected_first="$(printf '200\n200\n429')"
if [[ "$first" != "$expected_first" ]]; then
  echo "FAIL: client A must get 200, 200, then 429 even with a forged header. It got: $first"
  "${COMPOSE[@]}" logs --tail 40 api || true
  exit 1
fi
if [[ "$second" != "200" ]]; then
  echo "FAIL: client B must keep its own bucket and get 200. It got: $second"
  "${COMPOSE[@]}" logs --tail 40 api || true
  exit 1
fi

echo "OK: each client behind nginx has its own rate-limit bucket."
