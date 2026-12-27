"""Backup structure and restore tests for all systems (databases, documents and exports)."""
import io
import json
import zipfile
from pathlib import Path
from uuid import uuid4

from conftest import make_case, make_pdf
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import TruckCase
from app.services import tenancy

ADMIN = {"username": "testadmin", "password": "TestAdmin-Password-123!"}
TENANT_PASSWORD = "Restore-Admin-123!"


def _new_system(client, admin_headers):
    slug = f"restore-{uuid4().hex[:8]}"
    admin_username = f"admin-{slug}"
    response = client.post("/api/systems", headers=admin_headers, json={
        "name": "سازمان بازیابی", "slug": slug, "admin_full_name": "مدیر سازمان",
        "admin_username": admin_username, "admin_password": TENANT_PASSWORD})
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={
        "username": admin_username, "password": TENANT_PASSWORD, "system": slug})
    assert login.status_code == 200, login.text
    return response.json(), {"Authorization": f"Bearer {login.json()['access_token']}"}


def _upload_document(client, headers, case, marker, name="doc.pdf"):
    response = client.post(f"/api/cases/{case['id']}/attachments", headers=headers,
                           files={"file": (name, marker, "application/pdf")})
    assert response.status_code == 201, response.text
    return response.json()


def _delete_files(folder: Path):
    if folder.is_dir():
        for path in folder.rglob("*"):
            if path.is_file():
                path.unlink()


def test_all_systems_backup_has_separate_database_documents_and_exports_and_restores(client, admin_headers):
    system, tenant_headers = _new_system(client, admin_headers)
    slug = system["slug"]
    main_case = make_case(client, admin_headers, tractor_plate="11-111ب11", declaration_number="MAIN-RESTORE")
    tenant_case = make_case(client, tenant_headers, tractor_plate="22-222ب22", declaration_number="TENANT-RESTORE")
    main_marker = make_pdf('main-restore-document')
    tenant_marker = make_pdf('tenant-restore-document')
    main_doc = _upload_document(client, admin_headers, main_case, main_marker, "main.pdf")
    tenant_doc = _upload_document(client, tenant_headers, tenant_case, tenant_marker, "tenant.pdf")

    main_exports = Path(settings.export_dir)
    tenant_exports = Path(settings.systems_dir) / slug / "exports"
    main_inbox = Path(settings.accounting_inbox_dir)
    tenant_inbox = Path(settings.systems_dir) / slug / "accounting_inbox"
    for folder in (main_exports, tenant_exports, main_inbox, tenant_inbox):
        folder.mkdir(parents=True, exist_ok=True)
    main_export = f"main-export-{uuid4().hex[:8]}.zip"
    tenant_export = f"tenant-export-{uuid4().hex[:8]}.zip"
    main_inbox_file = f"main-inbox-{uuid4().hex[:8]}.txt"
    tenant_inbox_file = f"tenant-inbox-{uuid4().hex[:8]}.txt"
    (main_exports / main_export).write_bytes(b"main-export")
    (tenant_exports / tenant_export).write_bytes(b"tenant-export")
    (main_inbox / main_inbox_file).write_bytes(b"main-inbox")
    (tenant_inbox / tenant_inbox_file).write_bytes(b"tenant-inbox")

    backup = client.get("/api/admin/backup", headers=admin_headers)
    assert backup.status_code == 200, backup.text
    with zipfile.ZipFile(io.BytesIO(backup.content)) as zf:
        names = set(zf.namelist())
        info = json.loads(zf.read("backup-info.json"))
        assert "data/truck_cases.json" in names
        assert f"systems/{slug}/data/truck_cases.json" in names
        assert "documents/" in names and "exports/" in names and "accounting_inbox/" in names
        assert f"systems/{slug}/documents/" in names
        assert f"systems/{slug}/exports/" in names
        assert f"systems/{slug}/accounting_inbox/" in names
        assert f"exports/{main_export}" in names
        assert f"systems/{slug}/exports/{tenant_export}" in names
        assert f"accounting_inbox/{main_inbox_file}" in names
        assert f"systems/{slug}/accounting_inbox/{tenant_inbox_file}" in names
        main_meta = next(item for item in info["systems"] if item["is_default"])
        tenant_meta = next(item for item in info["systems"] if item["slug"] == slug)
        assert main_meta["document_files"] >= 1 and main_meta["export_files"] >= 1
        assert tenant_meta["document_files"] >= 1 and tenant_meta["export_files"] >= 1
        assert main_meta["accounting_inbox_files"] >= 1 and tenant_meta["accounting_inbox_files"] >= 1

    # Change data, delete original files and leave stray files after the backup.
    with SessionLocal() as db:
        row = db.get(TruckCase, main_case["id"])
        row.declaration_number = "MAIN-CHANGED"
        db.commit()
    factory = tenancy.session_factory_for_system_id(system["id"])
    with factory() as db:
        row = db.get(TruckCase, tenant_case["id"])
        row.declaration_number = "TENANT-CHANGED"
        db.commit()
    make_case(client, admin_headers, tractor_plate="33-333ب33", declaration_number="MAIN-AFTER")
    make_case(client, tenant_headers, tractor_plate="44-444ب44", declaration_number="TENANT-AFTER")
    _delete_files(Path(settings.upload_dir) / main_case["case_number"])
    _delete_files(Path(settings.systems_dir) / slug / "documents" / tenant_case["case_number"])
    (main_exports / main_export).unlink()
    (tenant_exports / tenant_export).unlink()
    (main_inbox / main_inbox_file).unlink()
    (tenant_inbox / tenant_inbox_file).unlink()
    (main_exports / "stray-after-backup.txt").write_text("stray")
    (tenant_exports / "stray-after-backup.txt").write_text("stray")

    restored = client.post("/api/admin/backup/restore", headers=admin_headers,
                           files={"file": ("backup.zip", backup.content, "application/zip")})
    assert restored.status_code == 200, restored.text
    result = restored.json()
    assert result["restored"] is True
    assert {item["slug"] for item in result["systems"]} >= {slug, "default"}

    # The logged-in admin and tenant admin stay usable after the table restore.
    main_cases = client.get("/api/cases", headers=admin_headers)
    assert main_cases.status_code == 200, main_cases.text
    main_declarations = {row["declaration_number"] for row in main_cases.json()}
    assert "MAIN-RESTORE" in main_declarations and "MAIN-AFTER" not in main_declarations
    tenant_cases = client.get("/api/cases", headers=tenant_headers)
    assert tenant_cases.status_code == 200, tenant_cases.text
    tenant_declarations = {row["declaration_number"] for row in tenant_cases.json()}
    assert "TENANT-RESTORE" in tenant_declarations and "TENANT-AFTER" not in tenant_declarations

    assert (main_exports / main_export).read_bytes() == b"main-export"
    assert (tenant_exports / tenant_export).read_bytes() == b"tenant-export"
    assert (main_inbox / main_inbox_file).read_bytes() == b"main-inbox"
    assert (tenant_inbox / tenant_inbox_file).read_bytes() == b"tenant-inbox"
    assert not (main_exports / "stray-after-backup.txt").exists()
    assert not (tenant_exports / "stray-after-backup.txt").exists()
    assert client.get(main_doc["download_url"], headers=admin_headers).content == main_marker
    assert client.get(tenant_doc["download_url"], headers=tenant_headers).content == tenant_marker


def test_tenant_backup_is_isolated_and_can_be_restored_by_owner_or_platform_admin(client, admin_headers):
    system, tenant_headers = _new_system(client, admin_headers)
    slug = system["slug"]
    tenant_case = make_case(client, tenant_headers, tractor_plate="55-555ب55", declaration_number="OWN-TENANT")
    marker = make_pdf('own-tenant-document')
    doc = _upload_document(client, tenant_headers, tenant_case, marker, "own.pdf")
    main_backup = client.get("/api/admin/backup", headers=admin_headers)
    assert main_backup.status_code == 200

    tenant_backup = client.get("/api/admin/backup", headers=tenant_headers)
    assert tenant_backup.status_code == 200, tenant_backup.text
    with zipfile.ZipFile(io.BytesIO(tenant_backup.content)) as zf:
        names = set(zf.namelist())
        info = json.loads(zf.read("backup-info.json"))
        assert info["backup_scope"] == "single_system"
        assert [item["slug"] for item in info["systems"]] == [slug]
        assert "data/truck_cases.json" in names
        assert "documents/" in names and "exports/" in names and "accounting_inbox/" in names
        assert not any(name.startswith("systems/") for name in names)

    # A tenant cannot restore the all-systems backup of the main database.
    forbidden = client.post("/api/admin/backup/restore", headers=tenant_headers,
                            files={"file": ("main.zip", main_backup.content, "application/zip")})
    assert forbidden.status_code == 403

    with tenancy.session_factory_for_system_id(system["id"])() as db:
        row = db.get(TruckCase, tenant_case["id"])
        row.declaration_number = "TENANT-CHANGED"
        db.commit()
    _delete_files(Path(settings.systems_dir) / slug / "documents" / tenant_case["case_number"])

    own_restore = client.post("/api/admin/backup/restore", headers=tenant_headers,
                              files={"file": ("tenant.zip", tenant_backup.content, "application/zip")})
    assert own_restore.status_code == 200, own_restore.text
    assert [item["slug"] for item in own_restore.json()["systems"]] == [slug]
    rows = client.get("/api/cases", headers=tenant_headers).json()
    assert [row["declaration_number"] for row in rows] == ["OWN-TENANT"]
    assert client.get(doc["download_url"], headers=tenant_headers).content == marker

    # The platform admin can also restore a single-system backup of one tenant.
    with tenancy.session_factory_for_system_id(system["id"])() as db:
        row = db.get(TruckCase, tenant_case["id"])
        row.declaration_number = "CHANGED-AGAIN"
        db.commit()
    by_platform = client.post("/api/admin/backup/restore", headers=admin_headers,
                              files={"file": ("tenant.zip", tenant_backup.content, "application/zip")})
    assert by_platform.status_code == 200, by_platform.text
    assert [row["declaration_number"] for row in client.get("/api/cases", headers=tenant_headers).json()] == ["OWN-TENANT"]


def test_encrypted_stored_backup_restore_checks_password_and_rejects_bad_zip(client, admin_headers, tmp_path):
    folder = str(tmp_path / "stored-backups")
    saved = client.put("/api/settings/backup", headers=admin_headers, json={
        "auto_enabled": False, "interval_hours": 24, "keep_count": 3, "folder": folder,
        "mirror_folder": "", "include_documents": True})
    assert saved.status_code == 200, saved.text
    marker = f"stored-export-{uuid4().hex[:8]}.zip"
    exports = Path(settings.export_dir)
    exports.mkdir(parents=True, exist_ok=True)
    (exports / marker).write_bytes(b"stored-export")
    make_case(client, admin_headers, tractor_plate="66-666ب66", declaration_number="STORED-RESTORE")

    run = client.post("/api/admin/backups/run?password=Secret-Backup-123!", headers=admin_headers)
    assert run.status_code == 200, run.text
    filename = run.json()["name"]
    (exports / marker).unlink()
    make_case(client, admin_headers, tractor_plate="77-777ب77", declaration_number="AFTER-STORED-BACKUP")

    wrong = client.post(f"/api/admin/backups/restore?filename={filename}&password=wrong-password", headers=admin_headers)
    assert wrong.status_code == 400
    assert not (exports / marker).exists()

    restored = client.post(f"/api/admin/backups/restore?filename={filename}&password=Secret-Backup-123!",
                           headers=admin_headers)
    assert restored.status_code == 200, restored.text
    assert (exports / marker).read_bytes() == b"stored-export"
    declarations = {row["declaration_number"] for row in client.get("/api/cases", headers=admin_headers).json()}
    assert "STORED-RESTORE" in declarations and "AFTER-STORED-BACKUP" not in declarations

    bad_zip = client.post("/api/admin/backup/restore", headers=admin_headers,
                          files={"file": ("broken.zip", b"not-a-zip", "application/zip")})
    assert bad_zip.status_code == 400
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("backup-info.json", "{}")
        zf.writestr("../outside.txt", "bad")
    unsafe = client.post("/api/admin/backup/restore", headers=admin_headers,
                         files={"file": ("evil.zip", evil.getvalue(), "application/zip")})
    assert unsafe.status_code == 400
    assert not (Path(folder).parent / "outside.txt").exists()


def test_restore_preserves_audit_append_only_guard(client, admin_headers):
    from sqlalchemy import text
    from app.db.schema_guards import apply_development_guards
    from app.db.session import engine

    apply_development_guards(engine)
    make_case(client, admin_headers, tractor_plate="88-888ب88", declaration_number="GUARD-RESTORE")
    backup = client.get("/api/admin/backup", headers=admin_headers)
    assert backup.status_code == 200
    restored = client.post("/api/admin/backup/restore", headers=admin_headers,
                           files={"file": ("guard.zip", backup.content, "application/zip")})
    assert restored.status_code == 200, restored.text
    with engine.connect() as conn:
        names = {row[0] for row in conn.execute(text(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_logs'")).all()}
        assert {"trg_audit_logs_no_update", "trg_audit_logs_no_delete"} <= names
    with engine.begin() as conn:
        row = conn.execute(text("SELECT id FROM audit_logs LIMIT 1")).first()
        assert row is not None
        try:
            conn.execute(text("DELETE FROM audit_logs"))
        except Exception as exc:  # noqa: BLE001
            assert "append-only" in str(exc).lower()
        else:
            raise AssertionError("audit delete was not blocked after restore")
    actions = {row["action"] for row in client.get("/api/audit-logs", headers=admin_headers).json()}
    assert "RESTORE_BACKUP" in actions
