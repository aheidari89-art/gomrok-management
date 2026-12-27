"""The Docker deployment must pass each real client address to the API.

If nginx appended to X-Forwarded-For, or the API trusted that list from anyone,
every user would share one rate-limit bucket or could spoof a fresh one.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "deployment" / "nginx" / "default.conf"
COMPOSE = ROOT / "deployment" / "docker-compose.yml"


def test_nginx_overwrites_forwarded_for_with_the_real_client():
    text = NGINX.read_text(encoding="utf-8")
    block = text[text.index("location /api/"):]
    block = block[:block.index("}")]
    assert "proxy_set_header X-Real-IP $remote_addr;" in block
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in block
    assert "$proxy_add_x_forwarded_for" not in text


def test_scale_infrastructure_has_workers_http2_cache_and_upstream_keepalive():
    nginx = NGINX.read_text(encoding="utf-8")
    compose = COMPOSE.read_text(encoding="utf-8")
    assert "listen 443 ssl;" in nginx and "http2 on;" in nginx
    assert "upstream api_backend" in nginx and "keepalive 32;" in nginx
    assert 'proxy_set_header Connection "";' in nginx
    assert "expires 1y;" in nginx and "location /assets/" in nginx
    assert "gzip on;" in nginx
    assert "API_WORKERS: ${API_WORKERS:-4}" in compose
    assert "--workers ${API_WORKERS:-4}" in compose
    assert "DB_POOL_SIZE: ${DB_POOL_SIZE:-10}" in compose
    assert "DB_MAX_OVERFLOW: ${DB_MAX_OVERFLOW:-20}" in compose
    assert "RUN_BACKGROUND_JOBS: \"false\"" in compose
    assert 'command: ["python", "-m", "app.worker"]' in compose


def test_compose_trusts_only_the_internal_network():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "TRUSTED_PROXIES:" in text
    assert "172.16.0.0/12" in text


def test_compose_can_set_the_rate_limit_for_the_deployment_check():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "RATE_LIMIT_PER_MINUTE: ${RATE_LIMIT_PER_MINUTE:-600}" in text


def test_compose_uses_shared_redis_for_rate_limits():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "  redis:" in text and "image: redis:7-alpine" in text
    assert 'test: ["CMD", "redis-cli", "ping"]' in text
    assert "REDIS_URL: ${REDIS_URL:-redis://redis:6379/0}" in text
    assert "RATE_LIMIT_REDIS_PREFIX: ${RATE_LIMIT_REDIS_PREFIX:-gomrok:rate_limit}" in text
    api = text[text.index("  api:"):text.index("  worker:")]
    assert "redis:" in api and "condition: service_healthy" in api
    assert "6379:6379" not in text


def test_docker_backup_and_compose_cover_every_system_database_and_file():
    script = (ROOT / "deployment" / "backup" / "backup_once.sh").read_text(encoding="utf-8")
    restore = (ROOT / "deployment" / "backup" / "restore_backup.sh").read_text(encoding="utf-8")
    compose = COMPOSE.read_text(encoding="utf-8")
    assert "tenant-${tenant_db}-${stamp}.sql.gz.enc" in script
    assert "systems-${stamp}.tar.gz.enc" in script
    assert "/systems" in script and "tar -czf" in script
    assert "tenant-*-${stamp}.sql.gz.enc" in restore and "/systems" in restore
    assert "systems:/systems" in compose


def test_docker_keeps_and_backs_up_accounting_inbox():
    script = (ROOT / "deployment" / "backup" / "backup_once.sh").read_text(encoding="utf-8")
    restore = (ROOT / "deployment" / "backup" / "restore_backup.sh").read_text(encoding="utf-8")
    compose = COMPOSE.read_text(encoding="utf-8")
    dockerfile = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    assert "ACCOUNTING_INBOX_DIR: /app/var/accounting_inbox" in compose
    assert "accounting_inbox:/app/var/accounting_inbox" in compose
    assert "accounting_inbox:/accounting_inbox" in compose
    assert "/app/var/accounting_inbox" in dockerfile
    assert "accounting-inbox-${stamp}.tar.gz.enc" in script
    assert "accounting-inbox-${stamp}.tar.gz.enc" in restore
    assert "/accounting_inbox" in script and "/accounting_inbox" in restore
    workflow = (ROOT / ".github" / "workflows" / "backup-drill.yml").read_text(encoding="utf-8")
    assert "/accounting_inbox" in workflow


def test_backup_is_staged_and_restore_checks_the_complete_set():
    script = (ROOT / "deployment" / "backup" / "backup_once.sh").read_text(encoding="utf-8")
    restore = (ROOT / "deployment" / "backup" / "restore_backup.sh").read_text(encoding="utf-8")
    loop = (ROOT / "deployment" / "backup" / "backup_loop.sh").read_text(encoding="utf-8")
    assert ".staging.XXXXXX" in script
    assert "SHA256-${stamp}.txt" in script
    assert "sha256sum -c" in restore
    assert "Missing backup manifest" in restore
    assert "--single-transaction" in restore
    assert "exit 130" in script and "exit 143" in restore
    assert "cleanup_old_backups" in loop
    assert "SHA256-*.txt" in loop


def test_tls_scripts_validate_before_changing_nginx():
    common = (ROOT / "scripts" / "tls_common.sh").read_text(encoding="utf-8")
    setup = (ROOT / "scripts" / "setup_tls.sh").read_text(encoding="utf-8")
    renew = (ROOT / "scripts" / "renew_tls.sh").read_text(encoding="utf-8")
    assert "nginx -t" in common
    assert "/certs/.fullchain.pem.new" in common
    assert "test -s /var/run/nginx.pid" in setup
    assert "--keep-until-expiring" in setup
    assert "renewal/$DOMAIN.conf" in renew
    assert "--cert-name" in renew


def test_nginx_assets_keep_the_security_headers():
    # An add_header in a location replaces every security header inherited from the server block.
    text = NGINX.read_text(encoding="utf-8")
    block = text[text.index("location /assets/"):]
    block = block[:block.index("}")]
    assert "expires 1y;" in block
    assert not any(line.strip().startswith("add_header") for line in block.splitlines())


def test_nginx_uses_the_configured_domain_and_modern_http2():
    text = NGINX.read_text(encoding="utf-8")
    assert "return 301 https://${DOMAIN}$request_uri;" in text
    assert "listen 443 ssl http2;" not in text
    assert "http2 on;" in text


def test_nginx_proxies_readiness_to_the_api():
    text = NGINX.read_text(encoding="utf-8")
    assert "location = /ready" in text
    assert "proxy_pass http://api_backend/ready;" in text


def test_uvicorn_trusts_proxy_headers_only_from_the_same_list():
    # "*" would let any container that reaches the API name its own client
    # address, so a caller could mint a fresh rate-limit bucket.
    text = COMPOSE.read_text(encoding="utf-8")
    command = next(line for line in text.splitlines() if "--forwarded-allow-ips" in line)
    assert "--forwarded-allow-ips=${TRUSTED_PROXIES:-172.16.0.0/12}" in command
    assert "forwarded-allow-ips='*'" not in text
