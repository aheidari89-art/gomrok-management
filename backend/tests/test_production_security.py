"""Production settings must not expose API docs or accept placeholder secrets."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app.core.config import settings
from app.main import CONTENT_SECURITY_POLICY, validate_production_settings

BACKEND = Path(__file__).resolve().parents[1]


def production_settings(monkeypatch, secret):
    monkeypatch.setattr(settings, 'environment', 'production')
    monkeypatch.setattr(settings, 'jwt_secret_key', secret)
    monkeypatch.setattr(settings, 'database_url', 'postgresql+psycopg://gomrok:secret@db:5432/gomrok')
    monkeypatch.setattr(settings, 'cors_origins', 'https://gomrok.example')
    monkeypatch.setattr(settings, 'backup_encryption_key', 'b' * 32)


def test_production_rejects_placeholder_jwt_secret(monkeypatch):
    production_settings(monkeypatch, 'CHANGE_ME_AT_LEAST_48_RANDOM_CHARACTERS_xxxxxxxxxxxxxxxxxxxxxxxx')
    with pytest.raises(RuntimeError, match='JWT_SECRET_KEY'):
        validate_production_settings()


def test_production_rejects_placeholder_backup_key(monkeypatch):
    production_settings(monkeypatch, 'a' * 48)
    monkeypatch.setattr(settings, 'backup_encryption_key', 'CHANGE_ME_BACKUP_ENCRYPTION_KEY')
    with pytest.raises(RuntimeError, match='BACKUP_ENCRYPTION_KEY'):
        validate_production_settings()
    monkeypatch.setattr(settings, 'backup_encryption_key', 'too-short')
    with pytest.raises(RuntimeError, match='BACKUP_ENCRYPTION_KEY'):
        validate_production_settings()


def test_production_accepts_random_secret_and_requires_postgres(monkeypatch):
    production_settings(monkeypatch, 'a' * 48)
    validate_production_settings()
    monkeypatch.setattr(settings, 'database_url', 'sqlite:///./production.sqlite3')
    monkeypatch.setattr(settings, 'single_user_mode', False)
    with pytest.raises(RuntimeError, match='PostgreSQL'):
        validate_production_settings()


def test_production_rejects_placeholder_database_password(monkeypatch):
    production_settings(monkeypatch, 'a' * 48)
    monkeypatch.setattr(settings, 'database_url',
                        'postgresql+psycopg://gomrok:CHANGE_ME_STRONG_DB_PASSWORD@db:5432/gomrok')
    with pytest.raises(RuntimeError, match='POSTGRES_PASSWORD'):
        validate_production_settings()


def test_production_rejects_placeholder_admin_password(monkeypatch):
    production_settings(monkeypatch, 'a' * 48)
    monkeypatch.setattr(settings, 'bootstrap_admin_password', 'CHANGE_ME_INITIAL_ADMIN_PASSWORD')
    with pytest.raises(RuntimeError, match='BOOTSTRAP_ADMIN_PASSWORD'):
        validate_production_settings()


def test_production_hides_api_docs_and_sends_csp():
    with tempfile.TemporaryDirectory(prefix='gomrok_prod_security_') as tmp:
        env = {**os.environ, 'ENVIRONMENT': 'production', 'JWT_SECRET_KEY': 'x' * 64,
               'SINGLE_USER_MODE': 'true', 'BACKUP_ENCRYPTION_KEY': 'b' * 32,
               'DATABASE_URL': f"sqlite:///{(Path(tmp) / 'prod.sqlite3').as_posix()}",
               'CORS_ORIGINS': 'https://gomrok.example', 'PYTHONPATH': str(BACKEND)}
        code = (
            "import json; "
            "from fastapi.testclient import TestClient; "
            "import app.main as m; "
            "c = TestClient(m.app); "
            "paths = ['/docs', '/redoc', '/openapi.json']; "
            "statuses = {p: c.get(p).status_code for p in paths}; "
            "root = c.get('/'); "
            "print(json.dumps({ "
            "'urls': [m.app.docs_url, m.app.redoc_url, m.app.openapi_url], "
            "'docs_in_root': 'docs' in root.json(), "
            "'root_status': root.status_code, "
            "'docs_statuses': statuses, "
            "'csp': root.headers.get('content-security-policy')}))"
        )
        result = subprocess.run([sys.executable, '-c', code], cwd=BACKEND, env=env,
                                capture_output=True, text=True, check=True, timeout=30)
    data = json.loads(result.stdout)
    assert data["urls"] == [None, None, None]
    assert data["docs_in_root"] is False
    assert data["root_status"] == 200
    assert data["docs_statuses"] == {"/docs": 404, "/redoc": 404, "/openapi.json": 404}
    assert data["csp"] == CONTENT_SECURITY_POLICY


def test_api_responses_send_content_security_policy(client):
    response = client.get("/api/mode")
    assert response.status_code == 200, response.text
    assert response.headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY


def test_development_docs_stay_usable_without_strict_csp(client):
    # Swagger UI loads CDN assets and inline script, so only its development pages skip the policy.
    response = client.get("/docs")
    assert response.status_code == 200
    assert "Content-Security-Policy" not in response.headers
