"""In-app backups must be encrypted; production refuses plaintext and uses BACKUP_ENCRYPTION_KEY."""
import io

import pyzipper
import pytest

from conftest import make_case
from app.core.config import settings
from app.db.session import SessionLocal
from app.services.backup import run_auto_backup_once


def _isolate_file_dirs(monkeypatch, tmp_path):
    """Point backup file folders at empty temp folders so other tests' exports do not slow encryption."""
    for name in ("upload_dir", "export_dir", "accounting_inbox_dir", "systems_dir"):
        folder = tmp_path / f"files-{name}"
        folder.mkdir()
        monkeypatch.setattr(settings, name, str(folder))


def _save_settings(client, headers, folder, auto_enabled=False):
    response = client.put("/api/settings/backup", headers=headers, json={
        "auto_enabled": auto_enabled, "interval_hours": 24, "keep_count": 3, "folder": str(folder),
        "mirror_folder": "", "include_documents": True})
    assert response.status_code == 200, response.text


def _read_member(data: bytes, password: str, name: str) -> bytes:
    with pyzipper.AESZipFile(io.BytesIO(data)) as zf:
        zf.setpassword(password.encode("utf-8"))
        return zf.read(name)


def test_production_backup_requires_encryption_and_uses_key_without_password(client, admin_headers, tmp_path, monkeypatch):
    _isolate_file_dirs(monkeypatch, tmp_path)
    folder = tmp_path / "prod-backups"
    _save_settings(client, admin_headers, folder)
    make_case(client, admin_headers, tractor_plate="11-111ب11", declaration_number="PROD-ENC-CASE")

    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "backup_encryption_key", "")
    refused = client.post("/api/admin/backups/run", headers=admin_headers)
    assert refused.status_code == 503
    assert "BACKUP_ENCRYPTION_KEY" in refused.json()["detail"]
    assert not folder.exists() or not list(folder.glob("*.zip"))
    refused_download = client.get("/api/admin/backup", headers=admin_headers)
    assert refused_download.status_code == 503

    key = "Prod-Backup-Key-0123456789!"
    monkeypatch.setattr(settings, "backup_encryption_key", key)
    run = client.post("/api/admin/backups/run", headers=admin_headers)
    assert run.status_code == 200, run.text
    assert run.json()["encrypted"] is True
    stored = (folder / run.json()["name"]).read_bytes()
    assert b"PROD-ENC-CASE" not in stored
    with pytest.raises(Exception):
        _read_member(stored, "wrong-key", "data/truck_cases.json")
    assert b"PROD-ENC-CASE" in _read_member(stored, key, "data/truck_cases.json")

    download = client.get("/api/admin/backup", headers=admin_headers)
    assert download.status_code == 200, download.text
    assert b"PROD-ENC-CASE" not in download.content
    assert b"PROD-ENC-CASE" in _read_member(download.content, key, "data/truck_cases.json")

    # Restoring a stored backup without a password falls back to the server key.
    make_case(client, admin_headers, tractor_plate="22-222ب22", declaration_number="AFTER-PROD-BACKUP")
    restored = client.post(f"/api/admin/backups/restore?filename={run.json()['name']}", headers=admin_headers)
    assert restored.status_code == 200, restored.text
    declarations = {row["declaration_number"] for row in client.get("/api/cases", headers=admin_headers).json()}
    assert "PROD-ENC-CASE" in declarations and "AFTER-PROD-BACKUP" not in declarations


def test_auto_backup_uses_backup_key_for_encryption(client, admin_headers, tmp_path, monkeypatch):
    _isolate_file_dirs(monkeypatch, tmp_path)
    folder = tmp_path / "auto-backups"
    key = "Auto-Backup-Key-0123456789!"
    monkeypatch.setattr(settings, "backup_encryption_key", key)
    _save_settings(client, admin_headers, folder, auto_enabled=True)
    make_case(client, admin_headers, tractor_plate="33-333ب33", declaration_number="AUTO-ENC-CASE")

    result = run_auto_backup_once(SessionLocal)
    assert result and result["encrypted"] is True
    stored = (folder / result["name"]).read_bytes()
    assert b"AUTO-ENC-CASE" not in stored
    assert b"AUTO-ENC-CASE" in _read_member(stored, key, "data/truck_cases.json")
