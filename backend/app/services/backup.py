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


def _is_default_scope(db) -> bool:
    """True when the session belongs to the main system (or is the server's main session factory)."""
    if "is_default_system" in db.info:
        return bool(db.info.get("is_default_system"))
    return not db.info.get("system_slug") and not db.info.get("system_id")


def _backup_tables(zf, db, prefix: str) -> dict[str, int]:
    from app.db.base import Base
    counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        rows = [dict(r._mapping) for r in db.execute(table.select()).all()]
        if table.name == "user_sessions":
            rows = [{k: v for k, v in r.items() if k != "refresh_token_hash"} for r in rows]
        counts[table.name] = len(rows)
        zf.writestr(f"{prefix}data/{table.name}.json", json.dumps(jsonable_encoder(rows), ensure_ascii=False, indent=1))
    return counts


def _backup_files(zf, root: Path, prefix: str) -> int:
    if not root.is_dir():
        return 0
    files = 0
    for path in sorted(root.rglob("*")):
        if path.is_file():
            zf.write(path, f"{prefix}{path.relative_to(root).as_posix()}")
            files += 1
    return files


def _backup_tenant_systems(zf, db, include_documents: bool) -> list[dict]:
    """Write every registered non-default system (its own database and all its files) into the ZIP."""
    from sqlalchemy import select
    from app.db.session import make_engine, make_session_factory
    from app.models import AppSystem

    rows = list(db.scalars(select(AppSystem).where(AppSystem.is_default.is_(False)).order_by(AppSystem.slug)).all())
    systems: list[dict] = []
    for row in rows:
        prefix = f"systems/{row.slug}/"
        tenant_engine = make_engine(row.database_url)
        try:
            factory = make_session_factory(tenant_engine)
            with factory() as tenant_db:
                counts = _backup_tables(zf, tenant_db, prefix)
        finally:
            tenant_engine.dispose()
        files = _backup_files(zf, Path(settings.systems_dir) / row.slug, prefix) if include_documents else 0
        systems.append({"slug": row.slug, "name": row.name, "is_default": False,
                        "is_active": bool(row.is_active), "tables": counts, "files": files})
    return systems


def build_backup(db, include_documents: bool = True, password: str | None = None) -> tuple[str, bytes]:
    """Build the backup ZIP.

    A main-system session backs up the main database plus every new system: each new
    system's database goes under systems/<slug>/data and its files under systems/<slug>/.
    A tenant session backs up only that system. The main system keeps the original paths
    (data/ and documents/) so existing backups stay compatible.
    """
    name = f"Gomrok-Backup-{file_stamp()}.zip"
    buffer = io.BytesIO()
    if password:
        import pyzipper
        zf = pyzipper.AESZipFile(buffer, "w", compression=pyzipper.ZIP_DEFLATED,
                                 encryption=pyzipper.WZ_AES)
        zf.setpassword(password.encode("utf-8"))
    else:
        zf = zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED)
    default_scope = _is_default_scope(db)
    with zf:
        systems_meta: list[dict] = []
        if default_scope:
            from app.services.tenancy import default_system_info, tenant_upload_dir
            main_system = default_system_info()
            counts = _backup_tables(zf, db, "")
            files = _backup_files(zf, Path(tenant_upload_dir(db)), "documents/") if include_documents else 0
            systems_meta.append({"slug": main_system["slug"], "name": main_system["name"], "is_default": True,
                                 "is_active": True, "tables": counts, "files": files})
            systems_meta.extend(_backup_tenant_systems(zf, db, include_documents))
        else:
            from app.services.tenancy import tenant_upload_dir
            slug = str(db.info.get("system_slug") or "system")
            system_name = str(db.info.get("system_name") or slug)
            counts = _backup_tables(zf, db, "")
            files = 0
            if include_documents:
                folder = Path(settings.systems_dir) / slug
                if folder.is_dir():
                    # Keep the tenant layout: documents/, exports/, accounting_inbox/.
                    files = _backup_files(zf, folder, "")
                else:
                    files = _backup_files(zf, Path(tenant_upload_dir(db)), "documents/")
            systems_meta.append({"slug": slug, "name": system_name, "is_default": False, "is_active": True,
                                 "tables": counts, "files": files})
        now = utcnow()
        zf.writestr("backup-info.json", json.dumps({
            "app_version": settings.app_version, "created_at": now.isoformat(),
            "created_at_jalali": f"{jalali_date(now)} {local_time(now)}",
            "tables": systems_meta[0]["tables"], "document_files": systems_meta[0]["files"],
            "backup_scope": "all_systems" if default_scope else "single_system",
            "system_count": len(systems_meta), "systems": systems_meta,
        }, ensure_ascii=False, indent=2))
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
