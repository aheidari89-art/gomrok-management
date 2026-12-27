"""Security regression tests: CSV injection, label safety, backup isolation and ZIP limits."""
import csv
import io
import zipfile
from pathlib import Path
from uuid import uuid4

from openpyxl import load_workbook

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import SystemLabel
from app.services.backup import save_backup_settings
from app.services.tenancy import session_factory_for_system_id
from app.main import redact_query_string
from conftest import make_case

ADMIN = {"username": "testadmin", "password": "TestAdmin-Password-123!"}
SYSTEM_ADMIN_PASSWORD = "System-Admin-123!"


def _new_system(client, headers):
    slug = f"org-{uuid4().hex[:8]}"
    username = f"admin-{slug}"
    response = client.post("/api/systems", headers=headers, json={
        "name": "سازمان امنیتی", "slug": slug, "admin_full_name": "مدیر سازمان",
        "admin_username": username, "admin_password": SYSTEM_ADMIN_PASSWORD})
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={
        "username": username, "password": SYSTEM_ADMIN_PASSWORD, "system": slug})
    assert login.status_code == 200, login.text
    return response.json(), {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_csv_exports_neutralize_spreadsheet_formulas(client, admin_headers):
    formula = '=HYPERLINK("http://evil.example","x")'
    reported = client.post("/api/errors/client", headers=admin_headers,
                           json={"message": formula, "path": "/cases"})
    assert reported.status_code == 200, reported.text
    errors_csv = client.get("/api/admin/errors/export?format=csv", headers=admin_headers)
    assert errors_csv.status_code == 200
    rows = list(csv.reader(io.StringIO(errors_csv.content.decode("utf-8-sig"))))
    messages = [row[11] for row in rows[1:] if len(row) > 11]
    assert "'" + formula in messages
    assert formula not in messages

    created = client.post("/api/users", headers=admin_headers, json={
        "username": "formula-user", "password": "Formula-Pass-123!", "full_name": "=SUM(1,1)",
        "role": "RECORDER"})
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={"username": "formula-user", "password": "Formula-Pass-123!"})
    assert login.status_code == 200, login.text
    make_case(client, {"Authorization": f"Bearer {login.json()['access_token']}"})
    audit_csv = client.get("/api/audit-logs/export?format=csv", headers=admin_headers)
    assert audit_csv.status_code == 200
    audit_rows = list(csv.reader(io.StringIO(audit_csv.content.decode("utf-8-sig"))))
    full_names = [row[2] for row in audit_rows[1:] if len(row) > 2]
    assert "'=SUM(1,1)" in full_names


def test_labels_reject_markup_and_formula_and_sanitize_restored_rows(client, admin_headers):
    for bad in ("<script>alert(1)</script>", "<b>عنوان</b>", "=CMD()", "+1", "-x", "@x", "خط\nدوم"):
        response = client.put("/api/system/labels", headers=admin_headers, json={"labels": {"truck": bad}})
        assert response.status_code == 422, (bad, response.text)

    with SessionLocal() as db:
        row = db.get(SystemLabel, "truck")
        row.value = "<img src=x onerror=alert(1)>"
        db.commit()
    loaded = client.get("/api/system/labels", headers=admin_headers).json()["labels"]
    assert loaded["truck"] == "تریلی"

    # A restored label that was stored directly in the database never reaches Excel as a formula.
    with SessionLocal() as db:
        row = db.get(SystemLabel, "truck")
        row.value = "=cmd|' /C calc'!A0"
        db.commit()
    make_case(client, admin_headers, declaration_number="LABEL-FORMULA")
    report = client.get("/api/reports/dashboard/export.xlsx", headers=admin_headers)
    assert report.status_code == 200, report.text
    workbook = load_workbook(io.BytesIO(report.content))
    values = [cell.value for ws in workbook.worksheets for row in ws.iter_rows() for cell in row if isinstance(cell.value, str)]
    assert not any(value.startswith("=cmd") for value in values)


def test_tenant_backup_folder_and_mirror_cannot_overlap_storage(client, admin_headers):
    system, tenant_headers = _new_system(client, admin_headers)
    slug = system["slug"]
    body = {"auto_enabled": False, "interval_hours": 24, "keep_count": 3,
            "folder": str(Path(settings.export_dir)), "mirror_folder": "", "include_documents": False}
    rejected = client.put("/api/settings/backup", headers=tenant_headers, json=body)
    assert rejected.status_code == 422, rejected.text

    for protected in (Path(settings.systems_dir), Path(settings.systems_dir) / slug / "documents",
                      Path(settings.upload_dir), Path(settings.accounting_inbox_dir)):
        body["folder"] = str(protected)
        assert client.put("/api/settings/backup", headers=tenant_headers, json=body).status_code == 422, protected

    external = Path(settings.systems_dir).parent / f"safe-backups-{uuid4().hex[:8]}"
    body["folder"] = str(external)
    body["mirror_folder"] = str(Path(settings.export_dir))
    assert client.put("/api/settings/backup", headers=tenant_headers, json=body).status_code == 422
    body["mirror_folder"] = ""
    assert client.put("/api/settings/backup", headers=tenant_headers, json=body).status_code == 200

    # Settings restored from an old/malicious backup must not bypass the check at runtime.
    with session_factory_for_system_id(system["id"])() as db:
        save_backup_settings(db, {"folder": str(Path(settings.export_dir)), "mirror_folder": ""})
        db.commit()
    assert client.get("/api/settings/backup", headers=tenant_headers).status_code == 422
    assert client.post("/api/admin/backups/run", headers=tenant_headers).status_code == 422
    assert not any(Path(settings.export_dir).glob(f"Gomrok-Backup-{slug}-*.zip"))


def test_restore_upload_size_and_zip_limits(client, admin_headers, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_bytes", 10)
    too_big = client.post("/api/admin/backup/restore", headers=admin_headers,
                          files={"file": ("big.zip", b"x" * 11, "application/zip")})
    assert too_big.status_code == 413, too_big.text
    monkeypatch.setattr(settings, "max_upload_bytes", 15 * 1024 * 1024)

    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("backup-info.json", "{}")
        zf.writestr("data/users.json", "x" * 5000)
    payload = {"file": ("bomb.zip", bomb.getvalue(), "application/zip")}

    monkeypatch.setattr("app.services.backup.MAX_ZIP_UNCOMPRESSED_BYTES", 50)
    rejected_size = client.post("/api/admin/backup/restore", headers=admin_headers, files=payload)
    assert rejected_size.status_code == 400 and "حجم" in rejected_size.json()["detail"]
    monkeypatch.setattr("app.services.backup.MAX_ZIP_UNCOMPRESSED_BYTES", 512 * 1024 * 1024)

    monkeypatch.setattr("app.services.backup.MAX_ZIP_ENTRIES", 1)
    rejected_entries = client.post("/api/admin/backup/restore", headers=admin_headers, files=payload)
    assert rejected_entries.status_code == 400 and "تعداد" in rejected_entries.json()["detail"]


def test_backup_password_header_and_query_redaction(client, admin_headers, tmp_path):
    folder = tmp_path / "secure-backups"
    saved = client.put("/api/settings/backup", headers=admin_headers, json={
        "auto_enabled": False, "interval_hours": 24, "keep_count": 3,
        "folder": str(folder), "mirror_folder": "", "include_documents": False})
    assert saved.status_code == 200, saved.text
    password = "Header-Secret-123!"
    made = client.post("/api/admin/backups/run", headers={**admin_headers, "X-Backup-Password": password})
    assert made.status_code == 200, made.text
    filename = made.json()["name"]

    # Without the password the encrypted stored backup is rejected, proving the header was used.
    missing = client.post(f"/api/admin/backups/restore?filename={filename}", headers=admin_headers)
    assert missing.status_code == 400
    restored = client.post(f"/api/admin/backups/restore?filename={filename}",
                           headers={**admin_headers, "X-Backup-Password": password})
    assert restored.status_code == 200, restored.text

    direct = client.get("/api/admin/backup", headers={**admin_headers, "X-Backup-Password": password})
    assert direct.status_code == 200 and direct.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(direct.content)) as zf:
        assert any(info.flag_bits & 0x1 for info in zf.infolist())

    redacted = redact_query_string("filename=Gomrok.zip&password=SuperSecret&refresh_token=tok&q=ok")
    assert "SuperSecret" not in redacted and "=tok" not in redacted
    assert "password=***" in redacted and "refresh_token=***" in redacted
    assert "filename=Gomrok.zip" in redacted and "q=ok" in redacted
