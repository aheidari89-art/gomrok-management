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


def test_compose_trusts_only_the_internal_network():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "TRUSTED_PROXIES:" in text
    assert "172.16.0.0/12" in text


def test_compose_can_set_the_rate_limit_for_the_deployment_check():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "RATE_LIMIT_PER_MINUTE: ${RATE_LIMIT_PER_MINUTE:-600}" in text


def test_docker_backup_and_compose_cover_every_system_database_and_file():
    script = (ROOT / "deployment" / "backup" / "backup_once.sh").read_text(encoding="utf-8")
    restore = (ROOT / "deployment" / "backup" / "restore_backup.sh").read_text(encoding="utf-8")
    compose = COMPOSE.read_text(encoding="utf-8")
    assert "tenant-${tenant_db}-${stamp}.sql.gz.enc" in script
    assert "systems-${stamp}.tar.gz.enc" in script
    assert "/systems" in script and "tar -czf" in script
    assert "tenant-*-${stamp}.sql.gz.enc" in restore and "/systems" in restore
    assert "systems:/systems" in compose


def test_nginx_proxies_readiness_to_the_api():
    text = NGINX.read_text(encoding="utf-8")
    assert "location = /ready" in text
    assert "proxy_pass http://api:8000/ready;" in text


def test_uvicorn_trusts_proxy_headers_only_from_the_same_list():
    # "*" would let any container that reaches the API name its own client
    # address, so a caller could mint a fresh rate-limit bucket.
    text = COMPOSE.read_text(encoding="utf-8")
    command = next(line for line in text.splitlines() if "--forwarded-allow-ips" in line)
    assert "--forwarded-allow-ips=${TRUSTED_PROXIES:-172.16.0.0/12}" in command
    assert "forwarded-allow-ips='*'" not in text
