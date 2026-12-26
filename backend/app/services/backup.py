"""Backup building, backup settings and the automatic backup loop."""
from __future__ import annotations
import io
import json
import logging
import threading
import zipfile
from datetime import timedelta
from pathlib import Path

from fastapi.encoders import jsonable_encoder

from app.core.config import settings
from app.models import AppSetting, utcnow
from app.services.jalali import file_stamp, jalali_date, local_time

DEFAULT_BACKUP_SETTINGS = {"auto_enabled": False, "interval_hours": 24, "keep_count": 10,
                           "folder": "./var/backups", "mirror_folder": "", "include_documents": True,
                           "last_auto_at": None, "last_auto_file": ""}
log = logging.getLogger("gomrok")


def get_backup_settings(db) -> dict:
    row = db.get(AppSetting, "backup")
    data = json.loads(row.value) if row else {}
    return {**DEFAULT_BACKUP_SETTINGS, **data}


def save_backup_settings(db, values: dict) -> dict:
    merged = {**get_backup_settings(db), **values}
    row = db.get(AppSetting, "backup")
    text = json.dumps(merged, ensure_ascii=False)
    if row:
        row.value = text; row.updated_at = utcnow()
    else:
        db.add(AppSetting(key="backup", value=text, updated_at=utcnow()))
    return merged


def build_backup(db, include_documents: bool = True, password: str | None = None) -> tuple[str, bytes]:
    from app.db.base import Base
    name = f"Gomrok-Backup-{file_stamp()}.zip"
    buffer = io.BytesIO()
    if password:
        import pyzipper
        zf = pyzipper.AESZipFile(buffer, "w", compression=pyzipper.ZIP_DEFLATED,
                                 encryption=pyzipper.WZ_AES)
        zf.setpassword(password.encode("utf-8"))
    else:
        zf = zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED)
    with zf:
        counts = {}
        for table in Base.metadata.sorted_tables:
            rows = [dict(r._mapping) for r in db.execute(table.select()).all()]
            if table.name == "user_sessions":
                rows = [{k: v for k, v in r.items() if k != "refresh_token_hash"} for r in rows]
            counts[table.name] = len(rows)
            zf.writestr(f"data/{table.name}.json", json.dumps(jsonable_encoder(rows), ensure_ascii=False, indent=1))
        files = 0
        from app.services.tenancy import tenant_upload_dir
        upload_root = Path(tenant_upload_dir(db))
        if include_documents and upload_root.is_dir():
            for path in upload_root.rglob("*"):
                if path.is_file():
                    zf.write(path, f"documents/{path.relative_to(upload_root).as_posix()}"); files += 1
        now = utcnow()
        zf.writestr("backup-info.json", json.dumps({"app_version": settings.app_version, "created_at": now.isoformat(),
                                                    "created_at_jalali": f"{jalali_date(now)} {local_time(now)}",
                                                    "tables": counts, "document_files": files}, ensure_ascii=False, indent=2))
    return name, buffer.getvalue()


def _folder(value: str) -> Path:
    folder = Path(value).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def backup_folder(cfg: dict) -> Path:
    return _folder(cfg.get("folder") or DEFAULT_BACKUP_SETTINGS["folder"])


def mirror_folder(cfg: dict) -> Path | None:
    value = (cfg.get("mirror_folder") or "").strip()
    return _folder(value) if value else None


def last_auto_mirror_saved(cfg: dict) -> bool | None:
    """True when the copy of the last automatic backup exists in the second folder."""
    value = (cfg.get("mirror_folder") or "").strip()
    if not value:
        return None
    name = cfg.get("last_auto_file") or ""
    return bool(name) and (Path(value).expanduser() / name).is_file()


def list_backups(cfg: dict) -> list[dict]:
    folder = Path(cfg.get("folder") or DEFAULT_BACKUP_SETTINGS["folder"]).expanduser()
    if not folder.is_dir():
        return []
    items = sorted(folder.glob("Gomrok-Backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "size": p.stat().st_size, "modified_at": p.stat().st_mtime} for p in items]


def prune_backups(cfg: dict, folder: Path | None = None) -> None:
    folder = folder or backup_folder(cfg)
    keep = max(1, int(cfg.get("keep_count") or 1))
    items = sorted(folder.glob("Gomrok-Backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in items[keep:]:
        old.unlink(missing_ok=True)


def save_backup_to_folder(db, password: str | None = None) -> dict:
    cfg = get_backup_settings(db)
    name, data = build_backup(db, cfg.get("include_documents", True), password=password)
    primary = backup_folder(cfg)
    (primary / name).write_bytes(data)
    prune_backups(cfg)
    result = {"name": name, "size": len(data), "folder": str(primary.resolve())}
    try:
        mirror = mirror_folder(cfg)
        if mirror and mirror.resolve() != primary.resolve():
            (mirror / name).write_bytes(data)
            prune_backups(cfg, mirror)
            result["mirror_folder"] = str(mirror.resolve())
    except OSError:
        log.exception("copying backup to the second folder failed")
    return result


def auto_backup_due(cfg: dict, now) -> bool:
    if not cfg.get("auto_enabled"):
        return False
    last = cfg.get("last_auto_at")
    if not last:
        return True
    from datetime import datetime
    return now - datetime.fromisoformat(last) >= timedelta(hours=max(1, int(cfg.get("interval_hours") or 24)))


def run_auto_backup_once(session_factory) -> dict | None:
    from app.services.audit import log_action
    with session_factory() as db:
        cfg = get_backup_settings(db)
        now = utcnow()
        if not auto_backup_due(cfg, now):
            return None
        result = save_backup_to_folder(db)
        save_backup_settings(db, {"last_auto_at": now.isoformat(), "last_auto_file": result["name"]})
        log_action(db, None, "BACKUP", "System", "auto-backup", new_value={"file": result["name"], "automatic": True})
        db.commit()
        return result


def start_auto_backup_loop(session_factory, check_every_seconds: int = 600) -> threading.Event:
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                run_auto_backup_once(session_factory)
            except Exception:
                log.exception("automatic backup failed")
            stop.wait(check_every_seconds)

    threading.Thread(target=loop, name="auto-backup", daemon=True).start()
    return stop
