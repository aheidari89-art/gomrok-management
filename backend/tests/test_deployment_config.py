"""The Docker deployment must pass each real client address to the API.

If nginx appended to X-Forwarded-For, or the API trusted that list from anyone,
every user would share one rate-limit bucket or could spoof a fresh one.
"""
import json
import subprocess
import sys
from pathlib import Path

import yaml

from app.main import CONTENT_SECURITY_POLICY

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "deployment" / "nginx" / "default.conf"
NGINX_ASSETS = ROOT / "deployment" / "nginx" / "assets-headers.conf"
COMPOSE = ROOT / "deployment" / "docker-compose.yml"
SECURITY_WORKFLOW = ROOT / ".github" / "workflows" / "security.yml"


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
    assert "  redis:" in text and "image: redis:7.4.12-alpine" in text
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


def test_nginx_sets_strict_csp_and_closes_api_docs():
    nginx = NGINX.read_text(encoding="utf-8")
    assets = NGINX_ASSETS.read_text(encoding="utf-8")
    csp_header = f'add_header Content-Security-Policy "{CONTENT_SECURITY_POLICY}" always;'
    assert csp_header in nginx
    assert csp_header in assets

    marker = "location ~ ^/(docs|redoc)(/|$)|^/openapi\\.json$ {"
    assert marker in nginx
    block = nginx[nginx.index(marker):]
    block = block[:block.index("}")]
    assert "return 404;" in block
    # Docs must never be proxied to the API or fall through to the SPA index.html.
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert f"proxy_pass http://api_backend{path}" not in nginx
    assert "try_files" not in block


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


def test_backup_is_copied_to_a_separate_offsite_folder():
    script = (ROOT / "deployment" / "backup" / "backup_once.sh").read_text(encoding="utf-8")
    restore = (ROOT / "deployment" / "backup" / "restore_backup.sh").read_text(encoding="utf-8")
    loop = (ROOT / "deployment" / "backup" / "backup_loop.sh").read_text(encoding="utf-8")
    compose = (ROOT / "deployment" / "docker-compose.yml").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "backup-drill.yml").read_text(encoding="utf-8")
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "BACKUP_OFFSITE_DIR:=/offsite" in script
    assert "BACKUP_OFFSITE_DIR must be a different folder from BACKUPS_DIR" in script
    assert 'cp -R "$stage/." "$offstage/"' in script
    assert 'publish_set "$offstage" "$BACKUP_OFFSITE_DIR"' in script
    assert "BACKUP_OFFSITE_DIR:=/offsite" in loop
    assert 'cleanup_folder "$BACKUP_OFFSITE_DIR"' in loop
    assert "BACKUPS_DIR:=/backups" in restore
    assert "DOCUMENTS_DIR:=/documents" in restore
    assert "SYSTEMS_DIR:=/systems" in restore
    assert "BACKUP_OFFSITE_DIR: /offsite" in compose
    assert "BACKUP_OFFSITE_PATH:?" in compose and ":/offsite" in compose
    assert compose.count("BACKUP_ENCRYPTION_KEY: ${BACKUP_ENCRYPTION_KEY:?Set BACKUP_ENCRYPTION_KEY in .env}") == 3
    assert "BACKUP_OFFSITE_PATH=" in env_example
    assert "BACKUP_OFFSITE_DIR: /offsite" in workflow
    assert "BACKUPS_DIR=/offsite sh deployment/backup/restore_backup.sh" in workflow
    assert 'grep -rq "before-backup" /offsite' in workflow


def _declared_base_images():
    images = set()
    dockerfiles = [*ROOT.glob("Dockerfile*"), *ROOT.glob("backend/Dockerfile*"),
                   *ROOT.glob("deployment/Dockerfile*")]
    for dockerfile in dockerfiles:
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if parts and parts[0].upper() == "FROM" and len(parts) > 1 and not parts[1].startswith("$"):
                images.add(parts[1])
    for line in COMPOSE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("image:"):
            image = stripped.split(":", 1)[1].strip()
            if image and "${" not in image:
                images.add(image)
    return images


def _script_base_images():
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "list_base_images.py")],
                            check=True, capture_output=True, text=True)
    assert result.stdout.startswith("images=")
    return set(json.loads(result.stdout.split("=", 1)[1]))


def _security_jobs():
    data = yaml.safe_load(SECURITY_WORKFLOW.read_text(encoding="utf-8"))
    return data["jobs"]


def _image_dockerfiles(matrix):
    return {item["image"]: item["dockerfile"] for item in matrix}


def test_security_workflow_runs_dependency_audits():
    workflow = SECURITY_WORKFLOW.read_text(encoding="utf-8")
    requirements = (ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8")
    dev_requirements = (ROOT / "backend" / "requirements-dev.txt").read_text(encoding="utf-8")
    package = (ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    assert "schedule:" in workflow and "workflow_dispatch:" in workflow
    assert "python -m pip_audit -r backend/requirements-dev.txt --ignore-vuln CVE-2026-137940" in workflow
    assert "npm audit --audit-level=moderate" in workflow
    assert "node-version: '22'" in workflow
    assert "pypdf>=7.2,<8" in requirements
    assert "pip-audit" in dev_requirements
    assert '"node": ">=22.12.0"' in package
    assert '"vitest": "^5.1.2"' in package
    assert '"electron": "^45.8.2"' in package
    assert '"@capacitor/core": "^8.7.2"' in package
    assert '"minimatch": "11.0.28"' in package


def _assert_grype_scan(step):
    assert step["uses"] == "anchore/scan-action@v7"
    options = step["with"]
    assert options["fail-build"] is True
    assert options["severity-cutoff"] == "high"
    assert options["only-fixed"] is True
    assert options["output-format"] == "table"


def test_security_workflow_scans_every_declared_base_image():
    jobs = _security_jobs()
    images = jobs["base-images"]
    assert images["outputs"]["images"] == "${{ steps.list.outputs.images }}"
    assert images["steps"][1]["run"] == 'python3 scripts/list_base_images.py >> "$GITHUB_OUTPUT"'
    scan = jobs["image-scan"]
    assert scan["needs"] == "base-images"
    assert scan["strategy"]["matrix"]["image"] == "${{ fromJSON(needs.base-images.outputs.images) }}"
    assert scan["steps"][0]["with"]["image"] == "${{ matrix.image }}"
    _assert_grype_scan(scan["steps"][0])
    assert _script_base_images() == _declared_base_images()


def test_security_workflow_scans_every_built_image():
    job = _security_jobs()["built-image-scan"]
    scan_matrix = _image_dockerfiles(job["strategy"]["matrix"]["include"])
    assert scan_matrix == {
        "api": "backend/Dockerfile",
        "web": "deployment/Dockerfile.frontend",
        "backup": "deployment/Dockerfile.backup",
    }
    docker_workflow = (ROOT / ".github" / "workflows" / "docker.yml").read_text(encoding="utf-8")
    published = yaml.safe_load(docker_workflow)["jobs"]["build-and-push"]["strategy"]["matrix"]["include"]
    assert scan_matrix == _image_dockerfiles(published)
    uses = [step.get("uses") for step in job["steps"]]
    assert "docker/setup-buildx-action@v3" in uses and "docker/build-push-action@v6" in uses
    build = next(step for step in job["steps"] if step.get("uses") == "docker/build-push-action@v6")
    assert build["with"]["file"] == "${{ matrix.dockerfile }}" and build["with"]["load"] is True
    scan = next(step for step in job["steps"] if step.get("uses") == "anchore/scan-action@v7")
    assert scan["with"]["image"] == "gomrok-scan-${{ matrix.image }}:ci"
    _assert_grype_scan(scan)


def test_dependabot_covers_dockerfiles_and_compose_images():
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    entries = {(item["package-ecosystem"], item["directory"]) for item in config["updates"]}
    assert {("docker", "/backend"), ("docker", "/deployment"),
            ("docker-compose", "/deployment")} <= entries
