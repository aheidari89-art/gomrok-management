"""Backup building, backup settings and the automatic backup loop."""
from __future__ import annotations
import io
import json
import logging
import re
import shutil
import tempfile
import threading
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app.core.config import settings
from app.models import AppSetting, utcnow
from app.services.jalali import file_stamp, jalali_date, local_time

DEFAULT_BACKUP_SETTINGS = {"auto_enabled": False, "interval_hours": 24, "keep_count": 10,
                           "folder": "./var/backups", "mirror_folder": "", "include_documents": True,
                           "last_auto_at": None, "last_auto_file": ""}
log = logging.getLogger("gomrok")
FILE_KINDS = ("documents", "exports", "accounting_inbox")
MAX_ZIP_ENTRIES = 20000
MAX_ZIP_UNCOMPRESSED_BYTES = 512 * 1024 * 1024


class BackupRestoreError(ValueError):
    """The selected file is not a valid or permitted backup for this restore."""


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


def backup_scope(db) -> str:
    """Empty for the main system; the slug for a tenant system. Scopes backup files per system."""
    return "" if _is_default_scope(db) else str(db.info.get("system_slug") or "system")


def _backup_name_pattern(scope: str) -> re.Pattern[str]:
    middle = f"{re.escape(scope)}-" if scope else ""
    return re.compile(rf"^Gomrok-Backup-{middle}\d{{8}}-\d{{6}}\.zip$")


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


def _default_storage_dirs() -> dict[str, Path]:
    return {"documents": Path(settings.upload_dir), "exports": Path(settings.export_dir),
            "accounting_inbox": Path(settings.accounting_inbox_dir)}


def _tenant_storage_dirs(slug: str) -> dict[str, Path]:
    base = Path(settings.systems_dir) / slug
    return {kind: base / kind for kind in FILE_KINDS}


def _backup_kind_folders(zf, dirs: dict[str, Path], prefix: str, include_files: bool) -> dict[str, int]:
    """Write each file folder separately and add a marker so empty folders can be restored too."""
    counts = {kind: 0 for kind in FILE_KINDS}
    if not include_files:
        return counts
    for kind in FILE_KINDS:
        target = f"{prefix}{kind}/"
        counts[kind] = _backup_files(zf, dirs[kind], target)
        zf.writestr(target, b"")
    return counts


def _file_meta(counts: dict[str, int]) -> dict:
    return {"files": sum(counts.values()), "file_sections": counts,
            "document_files": counts["documents"], "export_files": counts["exports"],
            "accounting_inbox_files": counts["accounting_inbox"]}


def _backup_tenant_systems(zf, db, include_documents: bool) -> list[dict]:
    """Write every registered non-default system separately: database, documents, exports and inbox."""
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
        folder_counts = _backup_kind_folders(zf, _tenant_storage_dirs(row.slug), prefix, include_documents)
        systems.append({"slug": row.slug, "name": row.name, "is_default": False,
                        "is_active": bool(row.is_active), "tables": counts, **_file_meta(folder_counts)})
    return systems


def build_backup(db, include_documents: bool = True, password: str | None = None) -> tuple[str, bytes]:
    """Build the backup ZIP.

    A main-system session backs up the main database plus every new system: each new
    system's database goes under systems/<slug>/data and its files under systems/<slug>/.
    A tenant session backs up only that system. The main system keeps the original paths
    (data/ and documents/) so existing backups stay compatible.
    """
    scope = backup_scope(db)
    stamp = file_stamp()
    name = f"Gomrok-Backup-{scope}-{stamp}.zip" if scope else f"Gomrok-Backup-{stamp}.zip"
    buffer = io.BytesIO()
    if password:
        import pyzipper
        zf = pyzipper.AESZipFile(buffer, "w", compression=pyzipper.ZIP_DEFLATED,
                                 encryption=pyzipper.WZ_AES)
        zf.setpassword(password.encode("utf-8"))
    else:
        zf = zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED)
    with zf:
        counts = _backup_tables(zf, db, "")
        if scope:
            # A tenant backup contains only that system: database, documents, exports and inbox.
            folder_counts = _backup_kind_folders(zf, _tenant_storage_dirs(scope), "", include_documents)
            system_name = str(db.info.get("system_name") or scope)
            systems_meta = [{"slug": scope, "name": system_name, "is_default": False, "is_active": True,
                             "tables": counts, **_file_meta(folder_counts)}]
        else:
            from app.services.tenancy import default_system_info
            main_system = default_system_info()
            folder_counts = _backup_kind_folders(zf, _default_storage_dirs(), "", include_documents)
            systems_meta = [{"slug": main_system["slug"], "name": main_system["name"], "is_default": True,
                             "is_active": True, "tables": counts, **_file_meta(folder_counts)}]
            systems_meta.extend(_backup_tenant_systems(zf, db, include_documents))
        now = utcnow()
        main_meta = systems_meta[0]
        zf.writestr("backup-info.json", json.dumps({
            "app_version": settings.app_version, "created_at": now.isoformat(),
            "created_at_jalali": f"{jalali_date(now)} {local_time(now)}",
            "tables": main_meta["tables"], "document_files": main_meta["document_files"],
            "export_files": main_meta["export_files"],
            "accounting_inbox_files": main_meta["accounting_inbox_files"], "files": main_meta["files"],
            "backup_scope": "all_systems" if not scope else "single_system",
            "system_count": len(systems_meta), "systems": systems_meta,
        }, ensure_ascii=False, indent=2))
    return name, buffer.getvalue()


def _folder(value: str) -> Path:
    folder = Path(value).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def ensure_backup_folder_allowed(folder: Path, scope: str) -> None:
    """A tenant backup folder must stay outside every storage folder of the service."""
    if not scope:
        return
    resolved = folder.expanduser().resolve()
    roots = (settings.systems_dir, settings.upload_dir, settings.export_dir, settings.accounting_inbox_dir)
    if any(_within(resolved, Path(raw).expanduser().resolve()) for raw in roots):
        raise HTTPException(422, "پوشه پشتیبان سیستم‌های فرعی نباید داخل پوشه اسناد، خروجی‌ها، صندوق حسابداری یا داده سیستم‌ها باشد؛ مسیر دیگری انتخاب کنید")


def backup_folder(cfg: dict, scope: str = "") -> Path:
    folder = Path(cfg.get("folder") or DEFAULT_BACKUP_SETTINGS["folder"]).expanduser()
    ensure_backup_folder_allowed(folder, scope)
    return _folder(str(folder))


def mirror_folder(cfg: dict, scope: str = "") -> Path | None:
    value = (cfg.get("mirror_folder") or "").strip()
    if not value:
        return None
    folder = Path(value).expanduser()
    ensure_backup_folder_allowed(folder, scope)
    return _folder(str(folder))


def last_auto_mirror_saved(cfg: dict, scope: str = "") -> bool | None:
    """True when the copy of the last automatic backup exists in the second folder."""
    value = (cfg.get("mirror_folder") or "").strip()
    if not value:
        return None
    folder = Path(value).expanduser()
    ensure_backup_folder_allowed(folder, scope)
    name = str(cfg.get("last_auto_file") or "")
    if not name or Path(name).name != name:
        return False
    return (folder / name).is_file()


def _backup_files_in(folder: Path, scope: str) -> list[Path]:
    if not folder.is_dir():
        return []
    pattern = _backup_name_pattern(scope)
    return [p for p in folder.iterdir() if p.is_file() and not p.is_symlink() and pattern.match(p.name)]


def list_backups(cfg: dict, scope: str = "") -> list[dict]:
    folder = Path(cfg.get("folder") or DEFAULT_BACKUP_SETTINGS["folder"]).expanduser()
    ensure_backup_folder_allowed(folder, scope)
    items = sorted(_backup_files_in(folder, scope), key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "size": p.stat().st_size, "modified_at": p.stat().st_mtime} for p in items]


def prune_backups(cfg: dict, scope: str = "", folder: Path | None = None) -> None:
    folder = folder or backup_folder(cfg)
    keep = max(1, int(cfg.get("keep_count") or 1))
    items = sorted(_backup_files_in(folder, scope), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in items[keep:]:
        old.unlink(missing_ok=True)


def save_backup_to_folder(db, password: str | None = None) -> dict:
    cfg = get_backup_settings(db)
    scope = backup_scope(db)
    name, data = build_backup(db, cfg.get("include_documents", True), password=password)
    primary = backup_folder(cfg, scope)
    (primary / name).write_bytes(data)
    prune_backups(cfg, scope)
    result = {"name": name, "size": len(data), "folder": str(primary.resolve())}
    try:
        mirror = mirror_folder(cfg, scope)
        if mirror and mirror.resolve() != primary.resolve():
            (mirror / name).write_bytes(data)
            prune_backups(cfg, scope, mirror)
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


def run_auto_backup_once(session_factory, system: dict | None = None) -> dict | None:
    """Run one system's automatic backup when its interval has passed. A tenant system needs its info."""
    from app.services.audit import log_action
    with session_factory() as db:
        if system is not None:
            from app.services.tenancy import set_request_system
            set_request_system(None, db, system)
        cfg = get_backup_settings(db)
        now = utcnow()
        if not auto_backup_due(cfg, now):
            return None
        result = save_backup_to_folder(db)
        save_backup_settings(db, {"last_auto_at": now.isoformat(), "last_auto_file": result["name"]})
        log_action(db, None, "BACKUP", "System", "auto-backup", new_value={"file": result["name"], "automatic": True})
        db.commit()
        return result


def _tenant_systems_for_backup(session_factory) -> list[dict]:
    from sqlalchemy import select
    from app.models import AppSystem
    from app.services.tenancy import system_info_from_row
    with session_factory() as db:
        rows = db.scalars(select(AppSystem).where(
            AppSystem.is_default.is_(False)).order_by(AppSystem.slug)).all()
        return [system_info_from_row(row) for row in rows]


def run_all_auto_backups(session_factory) -> list[dict]:
    """Run due automatic backups for the main system and every registered tenant system."""
    from app.db.session import make_engine, make_session_factory
    from app.services.tenancy import session_factory_for_system_id
    results: list[dict] = []
    for system in [None, *_tenant_systems_for_backup(session_factory)]:
        engine = None
        try:
            if system is None:
                factory = session_factory
            else:
                try:
                    factory = session_factory_for_system_id(system["id"])
                except HTTPException:
                    # Inactive systems still have data to protect in automatic backups.
                    engine = make_engine(system["database_url"])
                    factory = make_session_factory(engine)
            result = run_auto_backup_once(factory, system)
        except Exception:  # noqa: BLE001 - one broken system must not stop the other backups
            log.exception("automatic backup failed for system %s", system["slug"] if system else "default")
            continue
        finally:
            if engine is not None:
                engine.dispose()
        if result:
            results.append(result)
    return results


def start_auto_backup_loop(session_factory, check_every_seconds: int = 600) -> threading.Event:
    from app.core.db_lock import AUTO_BACKUP_LOCK_ID, advisory_lock
    stop = threading.Event()
    engine = getattr(session_factory, "kw", {}).get("bind")

    def loop():
        while not stop.is_set():
            try:
                # With several API workers only the process that owns the advisory lock runs backups.
                with advisory_lock(engine, AUTO_BACKUP_LOCK_ID, wait=False) as acquired:
                    if acquired:
                        run_all_auto_backups(session_factory)
            except Exception:
                log.exception("automatic backup failed")
            stop.wait(check_every_seconds)

    threading.Thread(target=loop, name="auto-backup", daemon=True).start()
    return stop


def read_backup_from_folder(db, filename: str) -> tuple[str, bytes]:
    """Read one backup file of the current system from its configured backup folder."""
    cfg = get_backup_settings(db)
    scope = backup_scope(db)
    if not filename or Path(filename).name != filename:
        raise HTTPException(404, "نسخه پشتیبان یافت نشد")
    folder = Path(cfg.get("folder") or DEFAULT_BACKUP_SETTINGS["folder"]).expanduser()
    ensure_backup_folder_allowed(folder, scope)
    for path in _backup_files_in(folder, scope):
        if path.name == filename:
            try:
                return filename, path.read_bytes()
            except OSError as exc:
                raise BackupRestoreError("خواندن فایل پشتیبان ممکن نشد") from exc
    raise HTTPException(404, "نسخه پشتیبان یافت نشد")


def _safe_zip_name(name: str) -> None:
    if (not name or "\x00" in name or "\\" in name or name.startswith("/")
            or re.match(r"^[A-Za-z]:", name)):
        raise BackupRestoreError("مسیر نامعتبر در فایل پشتیبان وجود دارد")
    parts = name.rstrip("/").split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise BackupRestoreError("مسیر نامعتبر در فایل پشتیبان وجود دارد")


def _open_backup_zip(data: bytes, password: str | None):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as probe:
            infos = probe.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupRestoreError("فایل انتخاب‌شده یک فایل ZIP معتبر نیست") from exc
    if len(infos) > MAX_ZIP_ENTRIES:
        raise BackupRestoreError("تعداد فایل‌های نسخه پشتیبان بیش از حد مجاز است")
    if sum(max(0, int(info.file_size or 0)) for info in infos) > MAX_ZIP_UNCOMPRESSED_BYTES:
        raise BackupRestoreError("حجم بازشده نسخه پشتیبان بیش از حد مجاز است")
    encrypted = any(info.flag_bits & 0x1 for info in infos)
    try:
        if encrypted:
            if not password:
                raise BackupRestoreError("این نسخه پشتیبان رمزگذاری شده است؛ رمز عبور را وارد کنید")
            import pyzipper
            zf = pyzipper.AESZipFile(io.BytesIO(data))
            zf.setpassword(password.encode("utf-8"))
        else:
            zf = zipfile.ZipFile(io.BytesIO(data))
    except BackupRestoreError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BackupRestoreError("باز کردن فایل پشتیبان ممکن نشد") from exc
    for info in zf.infolist():
        _safe_zip_name(info.filename)
    return zf


def _zip_read(zf, name: str) -> bytes:
    try:
        with zf.open(name) as handle:
            content = handle.read(MAX_ZIP_UNCOMPRESSED_BYTES + 1)
    except BackupRestoreError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BackupRestoreError("خواندن فایل پشتیبان ممکن نشد؛ رمز عبور یا سلامت فایل را بررسی کنید") from exc
    if len(content) > MAX_ZIP_UNCOMPRESSED_BYTES:
        raise BackupRestoreError("حجم فایل‌های نسخه پشتیبان بیش از حد مجاز است")
    return content


def _parse_backup_archive(zf) -> tuple[dict, list[dict]]:
    """Read metadata, every system's database rows and its separate file folders from a backup ZIP."""
    from app.db.base import Base
    from app.services.tenancy import default_system_info

    names = zf.namelist()
    if "backup-info.json" not in names:
        raise BackupRestoreError("فایل backup-info.json در نسخه پشتیبان وجود ندارد")
    try:
        info = json.loads(_zip_read(zf, "backup-info.json").decode("utf-8"))
    except BackupRestoreError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupRestoreError("اطلاعات نسخه پشتیبان معتبر نیست") from exc
    if not isinstance(info, dict):
        raise BackupRestoreError("اطلاعات نسخه پشتیبان معتبر نیست")
    default_system = default_system_info()
    default_slug = str(default_system["slug"]).strip().lower()
    raw_systems = info.get("systems")
    if not isinstance(raw_systems, list) or not raw_systems:
        raw_systems = [{"slug": default_slug, "name": default_system["name"], "is_default": True,
                        "is_active": True, "tables": info.get("tables") or {},
                        "document_files": info.get("document_files") or 0}]
        info["backup_scope"] = info.get("backup_scope") or "single_system"
    known_tables = set(Base.metadata.tables)
    entries: list[dict] = []
    seen_slugs: set[str] = set()
    used_prefixes: set[str] = set()
    for meta in raw_systems:
        if not isinstance(meta, dict):
            raise BackupRestoreError("فهرست سیستم‌های نسخه پشتیبان معتبر نیست")
        slug = str(meta.get("slug") or "").strip().lower()
        if not slug or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", slug):
            raise BackupRestoreError("نام سیستم در نسخه پشتیبان معتبر نیست")
        if slug in seen_slugs:
            raise BackupRestoreError("نام سیستم تکراری در نسخه پشتیبان وجود دارد")
        seen_slugs.add(slug)
        is_default = bool(meta.get("is_default")) or slug == default_slug
        tenant_prefix = f"systems/{slug}/"
        prefix = tenant_prefix if any(name.startswith(tenant_prefix) for name in names) else ""
        if prefix in used_prefixes:
            raise BackupRestoreError("ساختار پوشه‌های نسخه پشتیبان مبهم است")
        used_prefixes.add(prefix)
        tables: dict[str, list[dict]] = {}
        data_prefix = f"{prefix}data/"
        for name in names:
            if not name.startswith(data_prefix) or not name.endswith(".json"):
                continue
            table = name[len(data_prefix):-len(".json")]
            if "/" in table or table not in known_tables:
                continue
            try:
                rows = json.loads(_zip_read(zf, name).decode("utf-8"))
            except BackupRestoreError:
                raise
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise BackupRestoreError(f"داده جدول «{table}» در نسخه پشتیبان معتبر نیست") from exc
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise BackupRestoreError(f"داده جدول «{table}» در نسخه پشتیبان معتبر نیست")
            tables[table] = rows
        if not tables:
            raise BackupRestoreError(f"داده دیتابیس سیستم «{slug}» در نسخه پشتیبان پیدا نشد")
        name_set = set(names)
        sections: dict[str, dict] = {}
        for kind in FILE_KINDS:
            base = f"{prefix}{kind}/"
            present = base in name_set
            files: dict[str, bytes] = {}
            for name in names:
                if name == base or not name.startswith(base):
                    continue
                if zf.getinfo(name).is_dir():
                    present = True
                    continue
                relative = name[len(base):]
                if not relative:
                    continue
                files[relative] = _zip_read(zf, name)
                present = True
            sections[kind] = {"present": present, "files": files}
        entries.append({"slug": slug, "name": str(meta.get("name") or slug), "is_default": is_default,
                        "is_active": bool(meta.get("is_active", True)), "prefix": prefix,
                        "tables": tables, "file_sections": sections})
    if sum(1 for entry in entries if entry["is_default"]) > 1:
        raise BackupRestoreError("بیش از یک سیستم اصلی در نسخه پشتیبان وجود دارد")
    return info, entries


def _coerce_restore_rows(table, rows: list[dict]) -> list[dict]:
    from sqlalchemy import Boolean, Date, DateTime

    columns = {column.name: column for column in table.columns}
    prepared: list[dict] = []
    for row in rows:
        values: dict = {}
        for key, value in row.items():
            column = columns.get(key)
            if column is None:
                continue
            if value is not None:
                if isinstance(column.type, DateTime) and isinstance(value, str):
                    text = value[:-1] + "+00:00" if value.endswith("Z") else value
                    try:
                        value = datetime.fromisoformat(text)
                    except ValueError as exc:
                        raise BackupRestoreError(f"مقدار تاریخ در جدول «{table.name}» معتبر نیست") from exc
                elif isinstance(column.type, Date) and isinstance(value, str):
                    try:
                        value = date.fromisoformat(value)
                    except ValueError as exc:
                        raise BackupRestoreError(f"مقدار تاریخ در جدول «{table.name}» معتبر نیست") from exc
                elif isinstance(column.type, Boolean) and not isinstance(value, bool):
                    value = bool(value)
            values[key] = value
        prepared.append(values)
    return prepared


def _dedupe_backup_memberships(rows: list[dict]) -> list[dict]:
    if not rows or "username" not in rows[0]:
        return rows
    default_id = "00000000-0000-0000-0000-000000000001"
    ordered = sorted(rows, key=lambda row: (
        (row.get("username") or "").strip().lower(), str(row.get("created_at") or ""),
        0 if row.get("system_id") == default_id else 1, str(row.get("id") or "")))
    kept: list[dict] = []
    seen: set[str] = set()
    for row in ordered:
        key = (row.get("username") or "").strip().lower()
        if key in seen:
            continue
        seen.add(key)
        kept.append({**row, "username": key})
    return kept


def _disable_audit_guards(connection) -> list[str]:
    from sqlalchemy import text
    if connection.dialect.name == "sqlite":
        names = [row[0] for row in connection.execute(text(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='audit_logs'")).all()]
        for name in names:
            if name.startswith("trg_audit_logs_"):
                connection.execute(text(f'DROP TRIGGER IF EXISTS "{name}"'))
        return [name for name in names if name.startswith("trg_audit_logs_")]
    if connection.dialect.name == "postgresql":
        connection.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER USER"))
        return ["postgresql"]
    return []


def _enable_audit_guards(connection, state: list[str]) -> None:
    from sqlalchemy import text
    if not state:
        return
    if connection.dialect.name == "sqlite":
        from app.db.schema_guards import ensure_audit_append_only
        ensure_audit_append_only(connection)
    elif connection.dialect.name == "postgresql":
        connection.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER USER"))


def _restore_database_tables(session, prepared: dict[str, list[dict]]) -> dict[str, int]:
    from sqlalchemy import select
    from app.db.base import Base

    metadata = Base.metadata
    tables_data = {
        name: _coerce_restore_rows(metadata.tables[name],
                                  _dedupe_backup_memberships(rows) if name == "system_memberships" else rows)
        for name, rows in prepared.items()
        if name in metadata.tables and name != "user_sessions"
    }
    if not tables_data:
        raise BackupRestoreError("هیچ جدول قابل بازیابی در نسخه پشتیبان پیدا نشد")
    connection = session.connection()
    trigger_state = _disable_audit_guards(connection) if "audit_logs" in tables_data else []
    try:
        for table in reversed(metadata.sorted_tables):
            if table.name in tables_data:
                session.execute(table.delete())
        for table in metadata.sorted_tables:
            if table.name in tables_data and tables_data[table.name]:
                session.execute(table.insert(), tables_data[table.name])
        # Sessions are not restored from the backup; keep current sessions of restored users only.
        users_table = metadata.tables["users"]
        sessions_table = metadata.tables["user_sessions"]
        session.execute(sessions_table.delete().where(~sessions_table.c.user_id.in_(select(users_table.c.id))))
        _enable_audit_guards(connection, trigger_state)
        session.commit()
    except Exception:
        session.rollback()
        if trigger_state:
            try:
                _enable_audit_guards(session.connection(), trigger_state)
                session.commit()
            except Exception:  # noqa: BLE001
                session.rollback()
                log.exception("could not restore audit append-only guards after failed restore")
        raise
    return {name: len(rows) for name, rows in tables_data.items()}


def _replace_folder(target: Path, files: dict[str, bytes]) -> None:
    """Replace one documents/exports/inbox folder with the files from the backup."""
    target.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=".gomrok-restore-", dir=target.parent) as tmp_name:
            staged = Path(tmp_name)
            for relative, content in files.items():
                parts = relative.split("/")
                if not relative or relative.startswith("/") or "\\" in relative or any(
                        part in ("", ".", "..") for part in parts):
                    raise BackupRestoreError("مسیر نامعتبر در فایل پشتیبان وجود دارد")
                destination = staged.joinpath(*parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(content)
            for child in list(target.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            for child in staged.iterdir():
                shutil.move(str(child), str(target / child.name))
    except BackupRestoreError:
        raise
    except OSError as exc:
        raise BackupRestoreError("نوشتن فایل‌های بازیابی‌شده روی دیسک ممکن نشد") from exc


def _database_identity(url: str):
    from sqlalchemy.engine import make_url
    try:
        parsed = make_url(url)
        return parsed.get_backend_name(), parsed.host, parsed.port, parsed.database
    except Exception:  # noqa: BLE001
        return url


def restore_backup(db, data: bytes, password: str | None = None, actor=None) -> dict:
    """Restore the database(s), documents and exports from a backup ZIP.

    A main-system admin can restore all systems in the file (or one tenant backup). A tenant admin can
    restore only a single-system backup of their own system. Backups are fully validated before any
    live table or folder is changed. JSON tables are restored transactionally per database.
    """
    from sqlalchemy import select
    from sqlalchemy.exc import SQLAlchemyError
    from app.db.base import Base
    from app.db.session import make_engine, make_session_factory
    from app.models import AppSystem, User
    from app.services.audit import log_action
    from app.services.tenancy import default_system_info

    if not data:
        raise BackupRestoreError("فایل پشتیبان خالی است")
    scope_name = backup_scope(db)
    zf = _open_backup_zip(data, password)
    try:
        info, entries = _parse_backup_archive(zf)
    finally:
        zf.close()
    backup_scope_name = str(info.get("backup_scope") or "single_system")
    targets: list[dict] = []
    if scope_name:
        if backup_scope_name == "all_systems" or len(entries) != 1 or entries[0]["slug"] != scope_name:
            raise HTTPException(403, "این فایل پشتیبان مربوط به سیستم دیگری است و در این سیستم قابل بازیابی نیست")
        targets.append({"entry": entries[0], "use_current_db": True})
    else:
        registry = {row.slug: row for row in db.scalars(select(AppSystem)).all()}
        default_entry = next((entry for entry in entries if entry["is_default"]), None)
        backup_registry: dict[str, dict] = {}
        if default_entry and "systems" in default_entry["tables"]:
            for row in default_entry["tables"]["systems"]:
                if isinstance(row, dict) and isinstance(row.get("slug"), str):
                    backup_registry[row["slug"].strip().lower()] = row
        main_identity = _database_identity(settings.database_url)
        for entry in entries:
            if entry["is_default"]:
                targets.append({"entry": entry})
                continue
            registry_row = registry.get(entry["slug"])
            backup_row = backup_registry.get(entry["slug"])
            database_url = (registry_row.database_url if registry_row is not None else None) or (
                backup_row.get("database_url") if backup_row else None)
            if not database_url:
                raise BackupRestoreError(f"دیتابیس سیستم «{entry['slug']}» برای بازیابی پیدا نشد")
            if _database_identity(database_url) == main_identity:
                raise BackupRestoreError(f"نشانی دیتابیس سیستم «{entry['slug']}» با دیتابیس اصلی یکی است")
            targets.append({"entry": entry, "database_url": database_url})
    for target in targets:
        entry = target["entry"]
        prepared = {
            name: _coerce_restore_rows(Base.metadata.tables[name],
                                      _dedupe_backup_memberships(rows) if name == "system_memberships" else rows)
            for name, rows in entry["tables"].items()
            if name in Base.metadata.tables and name != "user_sessions"
        }
        if not prepared:
            raise BackupRestoreError("هیچ جدول قابل بازیابی در نسخه پشتیبان پیدا نشد")
        target["prepared"] = prepared
    ordered_targets = sorted(targets, key=lambda target: (
        1 if (target["entry"]["is_default"] or target.get("use_current_db")) else 0))
    summary_systems: list[dict] = []
    for target in ordered_targets:
        entry = target["entry"]
        engine = None
        if target["entry"]["is_default"] or target.get("use_current_db"):
            session = db
        else:
            engine = make_engine(target["database_url"])
            session = make_session_factory(engine)()
        try:
            try:
                table_counts = _restore_database_tables(session, target["prepared"])
            except BackupRestoreError:
                raise
            except SQLAlchemyError as exc:
                log.warning("backup rows do not fit database schema for %s", entry["slug"], exc_info=True)
                raise BackupRestoreError("داده‌های نسخه پشتیبان با ساختار دیتابیس سازگار نیست") from exc
            file_counts: dict[str, int] = {}
            dirs = _default_storage_dirs() if entry["is_default"] else _tenant_storage_dirs(entry["slug"])
            for kind in FILE_KINDS:
                section = entry["file_sections"][kind]
                if section["present"]:
                    _replace_folder(dirs[kind], section["files"])
                    file_counts[kind] = len(section["files"])
                else:
                    file_counts[kind] = 0
            actor_id = None
            if actor is not None:
                try:
                    if session.get(User, actor.id) is not None:
                        actor_id = actor.id
                except Exception:  # noqa: BLE001
                    session.rollback()
            log_action(session, actor_id, "RESTORE_BACKUP", "System", entry["slug"], new_value={
                "scope": backup_scope_name, "system": entry["slug"],
                "created_at": info.get("created_at"), "tables": table_counts, "files": file_counts})
            session.commit()
        finally:
            if engine is not None:
                session.close()
                engine.dispose()
        summary_systems.append({"slug": entry["slug"], "is_default": bool(entry["is_default"]),
                                "tables": table_counts, "files": file_counts})
    return {"restored": True, "backup_scope": backup_scope_name,
            "backup_created_at": info.get("created_at"), "systems": summary_systems,
            "message": "بازیابی نسخه پشتیبان با موفقیت انجام شد."}
