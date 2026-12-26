"""Real PostgreSQL checks for creating the independent database of a new system.

Skipped in the SQLite test run. CI's PostgreSQL migration job sets GOMROK_TEST_POSTGRES_URL
to a superuser URL so these tests create temporary roles/databases and remove them again.
"""
import os
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.services import tenancy

BACKEND_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_URL = os.environ.get("GOMROK_TEST_POSTGRES_URL", "")
PASSWORD = "PgTest-Pass-123!"
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="GOMROK_TEST_POSTGRES_URL is not set")


def _head_revision() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    return ScriptDirectory.from_config(config).get_current_head()


def _admin_execute(admin_url, sql: str, params: dict | None = None):
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            return connection.execute(text(sql), params or {})
    finally:
        engine.dispose()


class TempPostgres:
    def __init__(self, admin_url):
        self.admin_url = admin_url
        self.suffix = uuid4().hex[:10]
        self.roles: list[str] = []
        self.databases: list[str] = []

    def role(self, *, createdb: bool) -> str:
        name = f"gomrok_test_{'c' if createdb else 'n'}_{self.suffix}"
        _admin_execute(self.admin_url, f'CREATE ROLE "{name}" LOGIN PASSWORD \'{PASSWORD}\' '
                       f'{"CREATEDB" if createdb else "NOCREATEDB"}')
        self.roles.append(name)
        return name

    def database(self, owner: str, name: str | None = None) -> str:
        dbname = name or f"gomrok_test_db_{self.suffix}"
        _admin_execute(self.admin_url, f'CREATE DATABASE "{dbname}" OWNER "{owner}"')
        self.databases.append(dbname)
        return dbname

    def url(self, user: str | None = None, database: str | None = None, port: int | None = None) -> str:
        return self.admin_url.set(
            username=user or self.admin_url.username,
            password=PASSWORD if user else self.admin_url.password,
            database=database or self.admin_url.database,
            port=port or self.admin_url.port,
        ).render_as_string(hide_password=False)

    def database_exists(self, dbname: str) -> bool:
        result = _admin_execute(self.admin_url,
                                "SELECT 1 FROM pg_database WHERE datname = :name", {"name": dbname})
        return result.scalar() == 1

    def database_owner(self, dbname: str) -> str | None:
        return _admin_execute(self.admin_url,
                              "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = :name",
                              {"name": dbname}).scalar()

    def cleanup(self) -> None:
        # Tenant database names extend the main database name, so the unique suffix finds all of them.
        try:
            rows = _admin_execute(self.admin_url, "SELECT datname FROM pg_database WHERE datname LIKE :pattern",
                                  {"pattern": f"%{self.suffix}%"}).all()
            for (dbname,) in rows:
                try:
                    _admin_execute(self.admin_url, f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
                except Exception:  # noqa: BLE001 - cleanup is best effort
                    pass
        except Exception:  # noqa: BLE001
            pass
        for role in reversed(self.roles):
            try:
                _admin_execute(self.admin_url, f'DROP ROLE IF EXISTS "{role}"')
            except Exception:  # noqa: BLE001
                pass


@pytest.fixture()
def pg(monkeypatch):
    pg = TempPostgres(make_url(POSTGRES_URL))
    try:
        yield pg
    finally:
        pg.cleanup()


def _admin_spec(pg: TempPostgres) -> dict:
    return {"id": str(uuid4()), "username": f"admin_{uuid4().hex[:8]}", "password_hash": "not-used",
            "full_name": "مدیر سیستم آزمایشی", "mobile": None, "allowed_modules": None}


def _assert_tenant_initialized(url: str, admin: dict, expected_version: str) -> None:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            tables = connection.execute(text(
                "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")).scalar()
            usernames = {row[0] for row in connection.execute(text("SELECT username FROM users")).all()}
            label_count = connection.execute(text("SELECT count(*) FROM system_labels")).scalar()
            truck_label = connection.execute(text("SELECT value FROM system_labels WHERE key = 'truck'")).scalar()
            assert version == expected_version
            assert tables >= 20
            assert admin["username"] in usernames
            assert label_count and label_count >= 9 and truck_label == "تریلی"
    finally:
        engine.dispose()


def test_main_user_with_createdb_creates_and_stamps_tenant_database(pg, monkeypatch):
    app_role = pg.role(createdb=True)
    main_db = pg.database(app_role, f"gomrok_main_a_{pg.suffix}")
    monkeypatch.setattr(settings, "database_url", pg.url(app_role, main_db))
    monkeypatch.setattr(settings, "systems_admin_database_url", "")

    url = tenancy.target_database_url("org-a")
    slug_db = make_url(url).database
    assert slug_db and slug_db.endswith("_org-a")
    admin = _admin_spec(pg)
    tenancy.initialize_tenant_database(url, admin)
    _assert_tenant_initialized(url, admin, _head_revision())

    # Upgrade path: a tenant database at the previous revision reaches head.
    from alembic import command
    from alembic.config import Config
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.attributes["database_url"] = url
    command.downgrade(config, "0019_error_monitor")
    command.upgrade(config, "head")
    _assert_tenant_initialized(url, admin, _head_revision())


def test_limited_user_with_createdb_admin_gets_access_and_cleanup_drops_database(pg, monkeypatch):
    app_role = pg.role(createdb=False)
    creator_role = pg.role(createdb=True)
    main_db = pg.database(app_role, f"gomrok_main_b_{pg.suffix}")
    monkeypatch.setattr(settings, "database_url", pg.url(app_role, main_db))
    monkeypatch.setattr(settings, "systems_admin_database_url",
                        pg.url(creator_role, pg.admin_url.database))

    slug = f"org-b-{pg.suffix[:4]}"
    url = tenancy.target_database_url(slug)
    tenant_db = make_url(url).database
    assert tenant_db and pg.database_exists(tenant_db)
    # The creator role created the database, but the app user must be able to build the schema.
    assert pg.database_owner(tenant_db) in {creator_role, app_role}
    admin = _admin_spec(pg)
    tenancy.initialize_tenant_database(url, admin)
    _assert_tenant_initialized(url, admin, _head_revision())

    # Cleanup after a failed provisioning must remove the PostgreSQL database too, so a retry works.
    tenancy.cleanup_new_database(url)
    assert not pg.database_exists(tenant_db)
    retry_url = tenancy.target_database_url(slug)
    assert make_url(retry_url).database == tenant_db


def test_limited_user_with_superuser_admin_transfers_database_ownership(pg, monkeypatch):
    app_role = pg.role(createdb=False)
    main_db = pg.database(app_role, f"gomrok_main_c_{pg.suffix}")
    monkeypatch.setattr(settings, "database_url", pg.url(app_role, main_db))
    monkeypatch.setattr(settings, "systems_admin_database_url", pg.url())  # fixture superuser

    url = tenancy.target_database_url(f"org-c-{pg.suffix[:4]}")
    tenant_db = make_url(url).database
    assert pg.database_owner(tenant_db) == app_role
    admin = _admin_spec(pg)
    tenancy.initialize_tenant_database(url, admin)
    _assert_tenant_initialized(url, admin, _head_revision())


def test_permission_connection_and_server_errors_are_clear(pg, monkeypatch):
    app_role = pg.role(createdb=False)
    main_db = pg.database(app_role, f"gomrok_main_d_{pg.suffix}")
    monkeypatch.setattr(settings, "database_url", pg.url(app_role, main_db))

    # No CREATEDB and no admin URL: clear error, and no database is left behind.
    monkeypatch.setattr(settings, "systems_admin_database_url", "")
    slug = f"org-d-{pg.suffix[:4]}"
    with pytest.raises(HTTPException) as exc:
        tenancy.target_database_url(slug)
    assert exc.value.status_code == 500 and "CREATEDB" in exc.value.detail
    assert not pg.database_exists(f"{main_db}_{slug}")

    # Admin URL with a role that cannot connect: clear connection error.
    monkeypatch.setattr(settings, "systems_admin_database_url",
                        pg.url(f"missing_role_{pg.suffix}", pg.admin_url.database))
    with pytest.raises(HTTPException) as exc:
        tenancy.target_database_url(f"org-e-{pg.suffix[:4]}")
    assert exc.value.status_code == 500 and "اتصال" in exc.value.detail

    # Admin URL on another port: reject before connecting to a different server.
    creator_role = pg.role(createdb=True)
    monkeypatch.setattr(settings, "systems_admin_database_url",
                        pg.url(creator_role, pg.admin_url.database, port=(pg.admin_url.port or 5432) + 1))
    with pytest.raises(HTTPException) as exc:
        tenancy.target_database_url(f"org-f-{pg.suffix[:4]}")
    assert exc.value.status_code == 500 and "همان سرور" in exc.value.detail
