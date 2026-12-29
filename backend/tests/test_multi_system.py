from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.services import tenancy
from conftest import make_case, make_pdf


def test_sqlite_multi_system_is_refused_outside_development_and_tests(monkeypatch):
    monkeypatch.setattr(tenancy.settings, "environment", "production")
    with pytest.raises(HTTPException) as exc:
        tenancy.target_database_url("org-sqlite")
    assert exc.value.status_code == 409
    assert "PostgreSQL" in exc.value.detail

ADMIN = {"username": "testadmin", "password": "TestAdmin-Password-123!"}
SYSTEM_ADMIN_PASSWORD = "System-Admin-123!"


def _login(client, username, password, system=None, header_only=False):
    headers = {"X-System": system} if system and header_only else {}
    body = {"username": username, "password": password}
    if system and not header_only:
        body["system"] = system
    return client.post("/api/auth/login", json=body, headers=headers)


def _new_system(client, headers, **extra):
    slug = f"org-{uuid4().hex[:8]}"
    admin_username = f"admin-{slug}"
    payload = {
        "name": "شرکت آزمایشی", "slug": slug,
        "admin_full_name": "مدیر سیستم آزمایشی", "admin_username": admin_username,
        "admin_password": SYSTEM_ADMIN_PASSWORD, **extra,
    }
    response = client.post("/api/systems", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json(), admin_username


def _tenant_headers(client, system, admin_username):
    response = _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"])
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_system_has_its_own_database_and_users(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    assert system["slug"].startswith("org-") and system["is_default"] is False
    public = client.get("/api/auth/systems").json()
    assert {item["slug"] for item in public} >= {"default", system["slug"]}

    created = _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"])
    assert created.status_code == 200, created.text
    assert created.json()["system"]["slug"] == system["slug"]
    tenant_headers = {"Authorization": f"Bearer {created.json()['access_token']}"}
    make_case(client, tenant_headers, tractor_plate="77-777ب77", declaration_number="TENANT-1")
    tenant_cases = client.get("/api/cases", headers=tenant_headers).json()
    default_cases = client.get("/api/cases", headers=admin_headers).json()
    assert len(tenant_cases) == 1 and tenant_cases[0]["declaration_number"] == "TENANT-1"
    assert default_cases == []
    assert client.get("/api/sync/bootstrap", headers=tenant_headers).json()["cases"][0]["declaration_number"] == "TENANT-1"
    assert client.get("/api/sync/bootstrap", headers=admin_headers).json()["cases"] == []

    # The main admin is not a member of the new system and the new admin does not belong to the main system.
    assert _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"]).status_code == 401
    assert _login(client, admin_username, SYSTEM_ADMIN_PASSWORD).status_code == 401

    # Login with the X-System header instead of the body field also selects the same database.
    by_header = _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"], header_only=True)
    assert by_header.status_code == 200, by_header.text
    header_auth = {"Authorization": f"Bearer {by_header.json()['access_token']}"}
    assert len(client.get("/api/cases", headers=header_auth).json()) == 1

    # A tenant token cannot be pointed at another system by changing only the header.
    cross = client.get("/api/cases", headers={**tenant_headers, "X-System": "default"})
    assert cross.status_code == 200 and cross.json()[0]["declaration_number"] == "TENANT-1"


def test_postgres_url_schemes_use_the_installed_psycopg_driver():
    from app.core.config import Settings, normalize_database_url

    assert normalize_database_url("postgresql://u:p@h:5432/db") == "postgresql+psycopg://u:p@h:5432/db"
    assert normalize_database_url("postgres://u:p@h:5432/db") == "postgresql+psycopg://u:p@h:5432/db"
    assert normalize_database_url("postgresql+psycopg2://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
    assert normalize_database_url("sqlite:///local.db") == "sqlite:///local.db"
    loaded = Settings(database_url="postgresql://u:p@h/db",
                      systems_admin_database_url="postgres://admin:p@h/postgres")
    assert loaded.database_url == "postgresql+psycopg://u:p@h/db"
    assert loaded.systems_admin_database_url == "postgresql+psycopg://admin:p@h/postgres"


def test_tenant_database_is_stamped_and_migrates_to_head(client, admin_headers):
    from app.services.tenancy import upgrade_tenant_databases

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    upgrade_tenant_databases()
    assert client.get("/api/users", headers=tenant_headers).status_code == 200


def test_users_belong_to_one_system_only(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)

    # A user of the main system cannot be copied/assigned into another system.
    copied = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers,
                         json={"username": "testadmin", "password": "Another-Pass-123!", "full_name": "کپی مدیر"})
    assert copied.status_code == 409
    duplicated_in_tenant = client.post("/api/users", headers=tenant_headers, json={
        "username": "testadmin", "password": "Another-Pass-123!", "full_name": "کپی مدیر", "role": "RECORDER"})
    assert duplicated_in_tenant.status_code == 409

    # A brand-new account is created inside the tenant database only.
    created = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers, json={
        "username": "building-accountant", "password": "Building-Pass-123!", "full_name": "حسابدار ساختمان",
        "role": "ACCOUNTING"})
    assert created.status_code == 201, created.text
    assert created.json()["role"] == "ACCOUNTING" and created.json()["username"] == "building-accountant"
    assert _login(client, "building-accountant", "Building-Pass-123!", system=system["slug"]).status_code == 200
    assert _login(client, "building-accountant", "Building-Pass-123!").status_code == 401
    default_usernames = {u["username"] for u in client.get("/api/users", headers=admin_headers).json()}
    tenant_usernames = {u["username"] for u in client.get("/api/users", headers=tenant_headers).json()}
    assert "building-accountant" not in default_usernames and "testadmin" not in tenant_usernames

    # The same username cannot be created in a second system.
    other, _ = _new_system(client, admin_headers)
    duplicate_other = client.post(f"/api/systems/{other['id']}/members", headers=admin_headers, json={
        "username": "building-accountant", "password": "Other-Pass-123!", "full_name": "کاربر تکراری", "role": "RECORDER"})
    assert duplicate_other.status_code == 409
    duplicate_default = client.post("/api/users", headers=admin_headers, json={
        "username": "building-accountant", "password": "Other-Pass-123!", "full_name": "کاربر تکراری", "role": "RECORDER"})
    assert duplicate_default.status_code == 409

    # Users created inside a tenant through the normal users API also appear in its membership list.
    local = client.post("/api/users", headers=tenant_headers, json={
        "username": "trailer-recorder", "password": "Trailer-Pass-123!", "full_name": "ثبت‌کننده تریلی", "role": "RECORDER"})
    assert local.status_code == 201, local.text
    members = client.get(f"/api/systems/{system['id']}/members", headers=admin_headers).json()
    assert {m["username"] for m in members} >= {admin_username, "building-accountant", "trailer-recorder"}
    assert "trailer-recorder" not in {u["username"] for u in client.get("/api/users", headers=admin_headers).json()}


def test_remove_member_and_tenant_error_isolation(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_admin_headers = _tenant_headers(client, system, admin_username)
    created = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers, json={
        "username": "multi-accountant", "password": "Multi-Pass-123!", "full_name": "حسابدار سیستم",
        "role": "ACCOUNTING"}).json()
    user_id = created["user_id"]
    member_login = _login(client, "multi-accountant", "Multi-Pass-123!", system=system["slug"])
    assert member_login.status_code == 200, member_login.text
    member_headers = {"Authorization": f"Bearer {member_login.json()['access_token']}"}

    reported = client.post("/api/errors/client", headers=member_headers,
                           json={"message": "tenant-only-error", "source": "app"})
    assert reported.status_code == 200, reported.text
    tenant_errors = client.get("/api/admin/errors?status=all", headers=tenant_admin_headers).json()
    assert any(item["message"] == "tenant-only-error" for item in tenant_errors)
    default_errors = client.get("/api/admin/errors?status=all", headers=admin_headers).json()
    assert not any(item["message"] == "tenant-only-error" for item in default_errors)

    removed = client.delete(f"/api/systems/{system['id']}/members/{user_id}", headers=admin_headers)
    assert removed.status_code == 200, removed.text
    assert client.get("/api/cases", headers=member_headers).status_code == 401
    assert _login(client, "multi-accountant", "Multi-Pass-123!", system=system["slug"]).status_code == 401


def test_only_default_admin_manages_systems_and_inactive_system_is_blocked(client, admin_headers):
    plain_login = client.post("/api/users", headers=admin_headers, json={
        "username": "plain-user", "password": "Plain-Pass-123!", "full_name": "کاربر عادی", "role": "RECORDER"}).json()
    assert plain_login["id"]
    token = _login(client, "plain-user", "Plain-Pass-123!").json()["access_token"]
    plain_headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/systems", headers=plain_headers).status_code == 403
    assert client.post("/api/systems", headers=plain_headers, json={"name": "غیرمجاز"}).status_code == 403

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    assert client.get("/api/systems", headers=tenant_headers).status_code == 403

    off = client.patch(f"/api/systems/{system['id']}", headers=admin_headers, json={"is_active": False})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert client.get("/api/cases", headers=tenant_headers).status_code in {401, 403}
    assert _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"]).status_code == 403
    assert system["slug"] not in {item["slug"] for item in client.get("/api/auth/systems").json()}


def test_unknown_system_login_is_rejected(client):
    response = _login(client, ADMIN["username"], ADMIN["password"], system="no-such-system")
    assert response.status_code == 404


def test_automatic_backup_includes_tenant_database_and_files(client, admin_headers, tmp_path):
    import io
    import json
    import zipfile

    from app.db.session import SessionLocal
    from app.services.backup import run_auto_backup_once

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    make_case(client, tenant_headers, tractor_plate="66-666ب66", declaration_number="TENANT-BACKUP")
    marker = make_pdf('tenant-backup-document')
    uploaded = client.post("/api/cases", headers=tenant_headers,
                           json={"tractor_plate": "55-555ب55", "entry_at": "2026-11-08T10:00:00+03:30",
                                 "declaration_number": "TENANT-FILE"})
    assert uploaded.status_code == 201, uploaded.text
    case_id = uploaded.json()["id"]
    document = client.post(f"/api/cases/{case_id}/attachments", headers=tenant_headers,
                           files={"file": ("tenant.pdf", marker, "application/pdf")})
    assert document.status_code == 201, document.text
    export_dir = Path(settings.systems_dir) / system["slug"] / "exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    (export_dir / "tenant-export.zip").write_bytes(b"tenant-export")

    folder = str(tmp_path / "backups")
    settings_response = client.put("/api/settings/backup", headers=admin_headers, json={
        "auto_enabled": True, "interval_hours": 24, "keep_count": 3, "folder": folder,
        "include_documents": True})
    assert settings_response.status_code == 200, settings_response.text

    result = run_auto_backup_once(SessionLocal)
    assert result is not None and result["folder"] == str((tmp_path / "backups").resolve())
    archive = Path(folder) / result["name"]
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
        info = json.loads(zf.read("backup-info.json"))
        assert f"systems/{system['slug']}/data/truck_cases.json" in names
        tenant_data = json.loads(zf.read(f"systems/{system['slug']}/data/truck_cases.json"))
        main_data = json.loads(zf.read("data/truck_cases.json"))
        assert {row["declaration_number"] for row in tenant_data} == {"TENANT-BACKUP", "TENANT-FILE"}
        assert info["system_count"] == 2
        assert not any(row["declaration_number"] == "TENANT-BACKUP" for row in main_data)
        assert f"systems/{system['slug']}/exports/tenant-export.zip" in names
        document_files = [name for name in names
                          if name.startswith(f"systems/{system['slug']}/documents/") and name.endswith(".pdf")]
        assert document_files and zf.read(document_files[0]) == marker
        assert info["backup_scope"] == "all_systems"
        assert {item["slug"] for item in info["systems"]} == {"default", system["slug"]}

    # A tenant admin's own download must contain only that tenant system.
    own = client.get("/api/admin/backup", headers=tenant_headers)
    assert own.status_code == 200, own.text
    with zipfile.ZipFile(io.BytesIO(own.content)) as tenant_zip:
        own_names = set(tenant_zip.namelist())
        own_cases = json.loads(tenant_zip.read("data/truck_cases.json"))
        own_info = json.loads(tenant_zip.read("backup-info.json"))
        assert {row["declaration_number"] for row in own_cases} == {"TENANT-BACKUP", "TENANT-FILE"}
        assert own_info["backup_scope"] == "single_system"
        assert not any(name.startswith("systems/") for name in own_names)
        assert "exports/tenant-export.zip" in own_names
        own_docs = [name for name in own_names if name.startswith("documents/") and name.endswith(".pdf")]
        assert own_docs and tenant_zip.read(own_docs[0]) == marker


def test_tenant_automatic_backup_uses_its_own_settings(client, admin_headers, tmp_path):
    import json
    import zipfile

    from app.db.session import SessionLocal
    from app.services.backup import run_all_auto_backups

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    make_case(client, tenant_headers, tractor_plate="44-444ب44", declaration_number="TENANT-AUTO")

    # Both systems use the same folder; each automatic backup must follow its own settings and files.
    folder = tmp_path / "shared-backups"
    common = {"auto_enabled": True, "interval_hours": 24, "keep_count": 1,
              "folder": str(folder), "include_documents": False}
    assert client.put("/api/settings/backup", headers=admin_headers, json=common).status_code == 200
    assert client.put("/api/settings/backup", headers=tenant_headers, json=common).status_code == 200

    results = run_all_auto_backups(SessionLocal)
    names = {Path(item["name"]).name for item in results}
    main_name = next(name for name in names if system["slug"] not in name)
    tenant_name = next(name for name in names if name.startswith(f"Gomrok-Backup-{system['slug']}-"))
    assert names == {main_name, tenant_name}
    assert (folder / main_name).is_file() and (folder / tenant_name).is_file()

    with zipfile.ZipFile(folder / tenant_name) as zf:
        info = json.loads(zf.read("backup-info.json"))
        rows = json.loads(zf.read("data/truck_cases.json"))
        assert info["backup_scope"] == "single_system"
        assert [item["slug"] for item in info["systems"]] == [system["slug"]]
        assert [row["declaration_number"] for row in rows] == ["TENANT-AUTO"]
        assert not any(name.startswith("systems/") for name in zf.namelist())

    # Each system lists only its own files, and pruning a tenant backup keeps the main backup.
    main_list = [item["name"] for item in client.get("/api/settings/backup", headers=admin_headers).json()["backups"]]
    tenant_list = [item["name"] for item in client.get("/api/settings/backup", headers=tenant_headers).json()["backups"]]
    assert main_list == [main_name] and tenant_list == [tenant_name]
    assert run_all_auto_backups(SessionLocal) == []

    ran = client.post("/api/admin/backups/run", headers=tenant_headers)
    assert ran.status_code == 200, ran.text
    assert ran.json()["name"].startswith(f"Gomrok-Backup-{system['slug']}-")
    assert (folder / main_name).is_file()
    assert [item["name"] for item in ran.json()["backups"]] == [ran.json()["name"]]


def test_inactive_tenant_still_gets_its_scheduled_backup(client, admin_headers, tmp_path):
    from app.db.session import SessionLocal
    from app.services.backup import run_all_auto_backups

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    folder = tmp_path / "inactive-backups"
    saved = client.put("/api/settings/backup", headers=tenant_headers, json={
        "auto_enabled": True, "interval_hours": 24, "keep_count": 3,
        "folder": str(folder), "include_documents": False})
    assert saved.status_code == 200, saved.text
    disabled = client.patch(f"/api/systems/{system['id']}", headers=admin_headers,
                            json={"is_active": False})
    assert disabled.status_code == 200, disabled.text

    results = run_all_auto_backups(SessionLocal)
    names = [Path(item["name"]).name for item in results]
    assert len(names) == 1 and names[0].startswith(f"Gomrok-Backup-{system['slug']}-")
    assert (folder / names[0]).is_file()


def test_tenant_documents_live_in_the_system_folder(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    case = make_case(client, tenant_headers, tractor_plate="88-888ب88", declaration_number="TENANT-DOC")
    doc_bytes = make_pdf('tenant document')
    uploaded = client.post(f"/api/cases/{case['id']}/attachments", headers=tenant_headers,
                           files={"file": ("doc.pdf", doc_bytes, "application/pdf")})
    assert uploaded.status_code == 201, uploaded.text
    attachment = uploaded.json()
    downloaded = client.get(attachment["download_url"], headers=tenant_headers)
    assert downloaded.status_code == 200 and downloaded.content == doc_bytes
    assert client.get(attachment["download_url"], headers=admin_headers).status_code == 404
    folder = Path(settings.systems_dir) / system["slug"] / "documents" / case["case_number"]
    assert folder.is_dir() and any(folder.iterdir())
    assert Path(settings.systems_dir).is_dir()


def test_membership_table_enforces_global_username_uniqueness(client, admin_headers):
    import pytest
    from sqlalchemy import func, select
    from sqlalchemy.exc import IntegrityError

    from app.db.session import SessionLocal
    from app.models import AppSystem, SystemMembership

    with SessionLocal() as db:
        first = AppSystem(id=str(uuid4()), slug=f"db-a-{uuid4().hex[:6]}", name="اول",
                          database_url="sqlite://", is_active=True, is_default=False)
        second = AppSystem(id=str(uuid4()), slug=f"db-b-{uuid4().hex[:6]}", name="دوم",
                           database_url="sqlite://", is_active=True, is_default=False)
        db.add_all([first, second])
        db.flush()
        db.add(SystemMembership(id=str(uuid4()), system_id=first.id, user_id=str(uuid4()),
                                username="db-unique-user", full_name="کاربر اول", role="ADMIN"))
        db.commit()
        # Different letter case is also the same username for the database.
        db.add(SystemMembership(id=str(uuid4()), system_id=second.id, user_id=str(uuid4()),
                                username="DB-UNIQUE-USER", full_name="کاربر دوم", role="ADMIN"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert db.scalar(select(func.count()).select_from(SystemMembership).where(
            func.lower(SystemMembership.username) == "db-unique-user")) == 1


def test_duplicate_memberships_are_cleaned_up_before_adding_unique_indexes(tmp_path):
    from datetime import datetime, timedelta, timezone

    import pytest
    from sqlalchemy import create_engine, func, select, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session

    from app.db.base import Base
    from app.db.schema_guards import (GLOBAL_USERNAME_CI_INDEX, GLOBAL_USERNAME_INDEX,
                                      ensure_global_username_uniqueness)
    from app.models import AppSystem, SystemMembership

    engine = create_engine(f"sqlite:///{(tmp_path / 'legacy.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(text(f"DROP INDEX {GLOBAL_USERNAME_INDEX}"))
        connection.execute(text(f"DROP INDEX {GLOBAL_USERNAME_CI_INDEX}"))
    now = datetime.now(timezone.utc)
    default_id = "00000000-0000-0000-0000-000000000001"
    other_id = str(uuid4())
    with Session(engine) as db:
        db.add_all([
            AppSystem(id=default_id, slug="default", name="اصلی", database_url="sqlite://",
                      is_active=True, is_default=True),
            AppSystem(id=other_id, slug="other", name="دیگر", database_url="sqlite://",
                      is_active=True, is_default=False),
        ])
        db.flush()
        db.add_all([
            SystemMembership(id="membership-old", system_id=default_id, user_id=str(uuid4()),
                             username="SharedUser", full_name="قدیمی", role="ADMIN", created_at=now),
            SystemMembership(id="membership-new", system_id=other_id, user_id=str(uuid4()),
                             username=" shareduser ", full_name="تکراری", role="RECORDER",
                             created_at=now + timedelta(seconds=1)),
            SystemMembership(id="membership-solo", system_id=other_id, user_id=str(uuid4()),
                             username="solo", full_name="یکتا", role="RECORDER",
                             created_at=now + timedelta(seconds=2)),
        ])
        db.commit()

    with engine.begin() as connection:
        assert ensure_global_username_uniqueness(connection) == 1
    with engine.begin() as connection:
        assert ensure_global_username_uniqueness(connection) == 0
        index_names = {row[0] for row in connection.execute(text(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='system_memberships'"))}
        assert {GLOBAL_USERNAME_INDEX, GLOBAL_USERNAME_CI_INDEX} <= index_names
    with Session(engine) as db:
        rows = db.scalars(select(SystemMembership)).all()
        assert len(rows) == 2
        kept = next(row for row in rows if row.id == "membership-old")
        assert kept.username == "shareduser"
        assert db.scalar(select(func.count()).select_from(SystemMembership).where(
            func.lower(SystemMembership.username) == "shareduser")) == 1
        # The old duplicate username cannot be inserted again after cleanup.
        db.add(SystemMembership(id="membership-late", system_id=other_id, user_id=str(uuid4()),
                                username="SHAREDUSER", full_name="بعدی", role="RECORDER"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    engine.dispose()


def test_database_prevents_duplicate_username_when_precheck_is_bypassed(client, admin_headers, monkeypatch):
    from sqlalchemy import func, select

    from app.db.session import SessionLocal
    from app.models import SystemMembership, User
    from app.services import tenancy

    first, first_admin = _new_system(client, admin_headers)
    second, second_admin = _new_system(client, admin_headers)
    first_headers = _tenant_headers(client, first, first_admin)
    second_headers = _tenant_headers(client, second, second_admin)
    # Simulate two simultaneous requests that both passed the application pre-check.
    monkeypatch.setattr(tenancy, "username_used_by_other_system", lambda *args, **kwargs: False)

    created = client.post("/api/users", headers=first_headers, json={
        "username": "race-tenant", "password": "Race-Pass-123!", "full_name": "کاربر اول",
        "role": "RECORDER"})
    assert created.status_code == 201, created.text
    duplicate = client.post("/api/users", headers=second_headers, json={
        "username": "race-tenant", "password": "Race-Pass-123!", "full_name": "کاربر دوم",
        "role": "RECORDER"})
    assert duplicate.status_code == 409, duplicate.text
    with tenancy.session_factory_for_system_id(second["id"])() as tenant_db:
        assert tenant_db.scalar(select(User.id).where(func.lower(User.username) == "race-tenant")) is None
    with SessionLocal() as db:
        rows = db.scalars(select(SystemMembership).where(
            func.lower(SystemMembership.username) == "race-tenant")).all()
        assert len(rows) == 1 and rows[0].system_id == first["id"]
        assert db.scalar(select(User.id).where(func.lower(User.username) == "race-tenant")) is None

    # Platform-admin member creation in a tenant also reserves before committing the local user.
    member = client.post(f"/api/systems/{first['id']}/members", headers=admin_headers, json={
        "username": "race-member", "password": "Race-Pass-123!", "full_name": "عضو اول",
        "role": "RECORDER"})
    assert member.status_code == 201, member.text
    duplicate_member = client.post(f"/api/systems/{second['id']}/members", headers=admin_headers, json={
        "username": "race-member", "password": "Race-Pass-123!", "full_name": "عضو دوم",
        "role": "RECORDER"})
    assert duplicate_member.status_code == 409, duplicate_member.text
    with tenancy.session_factory_for_system_id(second["id"])() as tenant_db:
        assert tenant_db.scalar(select(User.id).where(func.lower(User.username) == "race-member")) is None
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SystemMembership).where(
            func.lower(SystemMembership.username) == "race-member")) == 1


def test_concurrent_database_claims_have_exactly_one_winner(client, admin_headers):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from fastapi import HTTPException
    from sqlalchemy import func, select

    from app.db.session import SessionLocal
    from app.models import AppSystem, SystemMembership
    from app.services import tenancy

    with SessionLocal() as db:
        systems = [AppSystem(id=str(uuid4()), slug=f"conc-{uuid4().hex[:6]}", name="هم‌زمان",
                             database_url="sqlite://", is_active=True, is_default=False) for _ in range(2)]
        db.add_all(systems)
        db.commit()
        system_ids = [item.id for item in systems]
    barrier = threading.Barrier(2)

    def attempt(index):
        barrier.wait(timeout=10)
        try:
            tenancy.claim_membership(system_ids[index], user_id=str(uuid4()),
                                     username="concurrent-claim", full_name="کاربر هم‌زمان",
                                     role="RECORDER")
            return 201
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert sorted(results) == [201, 409]
    with SessionLocal() as db:
        rows = db.scalars(select(SystemMembership).where(
            func.lower(SystemMembership.username) == "concurrent-claim")).all()
        assert len(rows) == 1 and rows[0].system_id in system_ids


def test_tenant_admin_cannot_read_global_service_log_or_change_ai_settings(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    assert client.get("/api/admin/diagnostics", headers=tenant_headers).status_code == 200
    assert client.get("/api/admin/service-log", headers=tenant_headers).status_code == 403
    assert client.post("/api/admin/ai-settings", headers=tenant_headers,
                       json={"token": "tenant-secret-123"}).status_code == 403
    assert client.get("/api/admin/service-log", headers=admin_headers).status_code == 200


def test_removed_member_cannot_return_after_username_moves_to_another_system(client, admin_headers):
    first, first_admin = _new_system(client, admin_headers)
    first_headers = _tenant_headers(client, first, first_admin)
    member = client.post("/api/users", headers=first_headers, json={
        "username": "moved-user", "password": "Moved-Pass-123!", "full_name": "کاربر جابه‌جا",
        "role": "RECORDER"})
    assert member.status_code == 201, member.text
    user_id = member.json()["id"]
    members = client.get(f"/api/systems/{first['id']}/members", headers=admin_headers).json()
    assert any(item["user_id"] == user_id and item["username"] == "moved-user" for item in members)
    assert client.delete(f"/api/systems/{first['id']}/members/{user_id}", headers=admin_headers).status_code == 200

    second, second_admin = _new_system(client, admin_headers)
    second_headers = _tenant_headers(client, second, second_admin)
    moved = client.post("/api/users", headers=second_headers, json={
        "username": "moved-user", "password": "Moved-Pass-123!", "full_name": "کاربر جدید",
        "role": "RECORDER"})
    assert moved.status_code == 201, moved.text
    reactivated = client.patch(f"/api/users/{user_id}", headers=first_headers, json={"is_active": True})
    assert reactivated.status_code == 409, reactivated.text
    users = client.get("/api/users", headers=first_headers).json()
    assert next(item for item in users if item["id"] == user_id)["is_active"] is False


def test_tenant_error_fallback_file_is_per_system(client, admin_headers):
    from app.services.errors import error_log_path

    system, _ = _new_system(client, admin_headers)
    assert error_log_path(system["id"]) == Path(settings.systems_dir) / system["slug"] / "errors.jsonl"
    assert error_log_path() == Path(settings.export_dir).parent / "errors.jsonl"
