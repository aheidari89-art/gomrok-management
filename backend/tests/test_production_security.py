"""Production settings must not expose API docs or accept placeholder secrets."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.config import settings
from app.main import validate_production_settings

BACKEND = Path(__file__).resolve().parents[1]


def production_settings(monkeypatch, secret):
    monkeypatch.setattr(settings, 'environment', 'production')
    monkeypatch.setattr(settings, 'jwt_secret_key', secret)
    monkeypatch.setattr(settings, 'database_url', 'postgresql+psycopg://gomrok:secret@db:5432/gomrok')
    monkeypatch.setattr(settings, 'cors_origins', 'https://gomrok.example')


def test_production_rejects_placeholder_jwt_secret(monkeypatch):
    production_settings(monkeypatch, 'CHANGE_ME_AT_LEAST_48_RANDOM_CHARACTERS_xxxxxxxxxxxxxxxxxxxxxxxx')
    with pytest.raises(RuntimeError, match='JWT_SECRET_KEY'):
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


def test_production_hides_api_docs():
    env = {**os.environ, 'ENVIRONMENT': 'production', 'JWT_SECRET_KEY': 'x' * 64,
           'DATABASE_URL': 'postgresql+psycopg://gomrok:secret@127.0.0.1:1/gomrok',
           'CORS_ORIGINS': 'https://gomrok.example', 'PYTHONPATH': str(BACKEND)}
    code = ('import app.main as m; '
            'print(m.app.docs_url, m.app.redoc_url, m.app.openapi_url, "docs" in m.root())')
    result = subprocess.run([sys.executable, '-c', code], cwd=BACKEND, env=env,
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == 'None None None False'
