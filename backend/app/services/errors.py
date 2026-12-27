"""Database error monitor: groups repeated errors and keeps one event per occurrence.

Server errors, client errors, sync failures and slow requests are stored in
error_groups/error_events. The legacy errors.jsonl file is an append-only fallback
used only when the database itself is unavailable; normal error logging never reads
or rewrites that file and does not take a global file lock.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import threading
from datetime import timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import AppSystem, ErrorEvent, ErrorGroup, utcnow

MAX_KEEP = 500
ERROR_SOURCES = ("server", "app", "sync", "slow")
# SQLite allows one writer at a time; concurrent error writes would otherwise lock
# each other while every session holds a read lock. PostgreSQL writes stay concurrent.
_sqlite_write_lock = threading.Lock()
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_NUMBER_RE = re.compile(r"\b\d{3,}\b")


@lru_cache(maxsize=1)
def _default_system_info() -> str:
    return f"{platform.system()} {platform.release()} ({platform.machine()}) / Python {platform.python_version()}"[:300]


def error_log_path(system_id: str | None = None) -> Path:
    path = Path(settings.export_dir).parent / "errors.jsonl"
    if system_id:
        from app.services.tenancy import DEFAULT_SYSTEM_ID
        if system_id != DEFAULT_SYSTEM_ID:
            slug = None
            try:
                with SessionLocal() as ctrl:
                    row = ctrl.get(AppSystem, system_id)
                if row is not None and not row.is_default:
                    slug = row.slug
            except Exception:  # noqa: BLE001 - error logging must never fail
                pass
            path = Path(settings.systems_dir) / (slug or system_id) / "errors.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _iso(value) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _as_text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.strip()
    return text[:limit] if text else None


def _fingerprint(source: str, message: str, path: str, method: str | None) -> str:
    def normalize(value: str) -> str:
        value = _UUID_RE.sub("<id>", value or "")
        value = _NUMBER_RE.sub("<n>", value)
        return " ".join(value.split()).casefold()
    raw = "\n".join((normalize(source), normalize(message)[:500], normalize(path)[:300], (method or "").upper()))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def error_event_dict(event: ErrorEvent) -> dict:
    return {
        "id": event.id, "ref": event.ref, "group_id": event.group_id, "at": _iso(event.created_at),
        "source": event.source, "message": event.message, "detail": event.detail or "", "path": event.path,
        "method": event.method, "status_code": event.status_code, "duration_ms": event.duration_ms,
        "user": event.username, "username": event.username, "user_id": event.user_id,
        "system": event.system_info, "system_info": event.system_info, "device_id": event.device_id,
        "app_version": event.app_version, "user_agent": event.user_agent,
        "sync_info": event.sync_info, "context": event.context_json,
    }


def error_group_dict(group: ErrorGroup) -> dict:
    seen = _iso(group.last_seen_at)
    return {
        "id": group.id, "fingerprint": group.fingerprint, "source": group.source, "message": group.message,
        "path": group.path, "occurrence_count": int(group.occurrence_count or 0),
        "first_seen_at": _iso(group.first_seen_at), "last_seen_at": seen,
        "resolved": group.resolved_at is not None, "resolved_at": _iso(group.resolved_at),
        "resolved_by": group.resolved_by, "resolution_note": group.resolution_note,
        "last_ref": group.last_ref, "last_user": group.last_user, "last_user_id": group.last_user_id,
        "last_device_id": group.last_device_id, "last_app_version": group.last_app_version,
        "last_system": group.last_system_info, "last_system_info": group.last_system_info,
        # Compatibility fields for older admin clients/tests.
        "ref": group.last_ref, "at": seen, "user": group.last_user,
    }


def _append_legacy_file(entry: dict, system_id: str | None = None) -> None:
    """Append one JSON line without reading or rewriting the rest of the file."""
    try:
        file = error_log_path(system_id)
        payload = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
    except OSError:
        pass


def _tail_lines(file: Path, limit: int) -> list[str]:
    """Read only the last ``limit`` lines of a (possibly large) legacy file."""
    if limit <= 0 or not file.exists():
        return []
    block_size = 64 * 1024
    try:
        with file.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            position = stream.tell()
            data = b""
            while position > 0 and data.count(b"\n") <= limit:
                step = min(block_size, position)
                position -= step
                stream.seek(position)
                data = stream.read(step) + data
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()[-limit:]


def _write_error_event(db, *, fingerprint: str, ref: str, source: str, message: str, detail: str,
                       path: str, user: str | None, user_id: str | None, system_info: str, device_id: str | None,
                       app_version: str, method: str | None, status_code: int | None, duration_ms: int | None,
                       user_agent: str | None, sync_text: str | None, context_text: str | None) -> None:
    now = utcnow()
    group = db.scalar(select(ErrorGroup).where(ErrorGroup.fingerprint == fingerprint))
    if group is None:
        group = ErrorGroup(id=str(uuid4()), fingerprint=fingerprint, source=source, message=message,
                           path=path, occurrence_count=0, first_seen_at=now, last_seen_at=now)
        db.add(group)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            group = db.scalar(select(ErrorGroup).where(ErrorGroup.fingerprint == fingerprint))
            if group is None:
                raise
    # Atomic increment keeps the count correct when several requests/workers report
    # the same error at once. A new occurrence reopens a resolved group.
    db.execute(
        update(ErrorGroup).where(ErrorGroup.id == group.id).values(
            source=source, message=message, path=path,
            occurrence_count=func.coalesce(ErrorGroup.occurrence_count, 0) + 1,
            last_seen_at=now, last_ref=ref, last_user=user, last_user_id=user_id,
            last_device_id=device_id, last_app_version=app_version,
            last_system_info=system_info,
            resolved_at=None, resolved_by=None, resolution_note=None,
        ).execution_options(synchronize_session=False)
    )
    db.add(ErrorEvent(
        id=str(uuid4()), ref=ref, group_id=group.id, source=source, message=message,
        detail=detail or None, path=path, method=method, status_code=status_code,
        duration_ms=duration_ms, user_id=user_id, username=user, system_info=system_info,
        device_id=device_id, app_version=app_version,
        user_agent=(user_agent or None) and user_agent[:300], sync_info=sync_text,
        context_json=context_text, created_at=now,
    ))


def record_error(source: str, message: str, detail: str = "", path: str = "", user: str | None = None, *,
                 user_id: str | None = None, system_info: str | None = None, device_id: str | None = None,
                 app_version: str | None = None, method: str | None = None, status_code: int | None = None,
                 duration_ms: int | None = None, user_agent: str | None = None, sync_info: Any = None,
                 context: Any = None, system_id: str | None = None, db=None) -> str:
    """Record one error occurrence and return its short tracking code.

    When ``db`` is given (the slow-request middleware passes the request's own
    session) the event uses that session instead of checking out a second pooled
    connection. That avoids exhausting the pool when many requests are slow at
    the same time, and a rollback first releases any read lock held by the route.
    """
    ref = uuid4().hex[:8].upper()
    source = (source or "app").strip().lower()[:20]
    message = (message or "خطای ناشناخته")[:500]
    path = (path or "")[:300]
    detail = (detail or "")[-8000:]
    system_info = (system_info or _default_system_info())[:300]
    app_version = (app_version or settings.app_version)[:40]
    sync_text = _as_text(sync_info, 6000)
    context_text = _as_text(context, 6000)
    fingerprint = _fingerprint(source, message, path, method)
    entry = {
        "ref": ref, "at": utcnow().isoformat(), "source": source, "message": message, "detail": detail,
        "path": path, "user": user, "user_id": user_id, "system": system_info, "device_id": device_id,
        "app_version": app_version, "method": method, "status_code": status_code, "duration_ms": duration_ms,
        "user_agent": user_agent, "sync_info": sync_text, "context": context_text,
    }
    fields = dict(fingerprint=fingerprint, ref=ref, source=source, message=message, detail=detail,
                  path=path, user=user, user_id=user_id, system_info=system_info, device_id=device_id,
                  app_version=app_version, method=method, status_code=status_code, duration_ms=duration_ms,
                  user_agent=user_agent, sync_text=sync_text, context_text=context_text)
    def _is_sqlite(session) -> bool:
        try:
            return session.get_bind().dialect.name == "sqlite"
        except Exception:  # noqa: BLE001 - fall back to the normal path
            return False

    if db is not None:
        try:
            sqlite = _is_sqlite(db)
            try:
                db.rollback()
            except Exception:
                pass
            if sqlite:
                # Release the pooled connection while waiting for the SQLite write lock,
                # so queued requests can still use other pool slots for their reads.
                db.close()
                with _sqlite_write_lock:
                    _write_error_event(db, **fields)
                    db.commit()
            else:
                _write_error_event(db, **fields)
                db.commit()
            return ref
        except Exception:  # noqa: BLE001 - error logging must never break the request
            try:
                db.rollback()
            except Exception:
                pass
            _append_legacy_file(entry, system_id)
            return ref
    for _attempt in range(2):
        try:
            if system_id:
                from app.services.tenancy import session_factory_for_system_id
                session_factory = session_factory_for_system_id(system_id)
            else:
                session_factory = SessionLocal
            with session_factory() as own_db:
                if _is_sqlite(own_db):
                    with _sqlite_write_lock:
                        _write_error_event(own_db, **fields)
                        own_db.commit()
                else:
                    _write_error_event(own_db, **fields)
                    own_db.commit()
            return ref
        except IntegrityError:
            continue
        except Exception:  # noqa: BLE001 - error logging must never break the request
            break
    _append_legacy_file(entry, system_id)
    return ref


def _find_group(db, group_id: str) -> ErrorGroup | None:
    group = db.get(ErrorGroup, group_id)
    if group is not None:
        return group
    candidate = (group_id or "").strip()
    return db.scalar(select(ErrorGroup).where(or_(
        ErrorGroup.fingerprint == candidate, ErrorGroup.last_ref == candidate.upper())))


def list_error_groups(db, *, source: str | None = None, status: str | None = None, q: str | None = None,
                      username: str | None = None, device_id: str | None = None,
                      app_version: str | None = None, limit: int = 100) -> list[dict]:
    """Grouped errors, newest first and open before resolved; filters are optional."""
    stmt = select(ErrorGroup)
    if source:
        stmt = stmt.where(ErrorGroup.source == source)
    state = (status or "all").strip().lower()
    if state in {"open", "unresolved"}:
        stmt = stmt.where(ErrorGroup.resolved_at.is_(None))
    elif state in {"resolved", "closed"}:
        stmt = stmt.where(ErrorGroup.resolved_at.is_not(None))
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(or_(
            ErrorGroup.message.ilike(pattern), ErrorGroup.path.ilike(pattern),
            ErrorGroup.last_user.ilike(pattern), ErrorGroup.last_device_id.ilike(pattern),
            ErrorGroup.last_app_version.ilike(pattern), ErrorGroup.last_ref.ilike(pattern),
        ))
    if username and username.strip():
        stmt = stmt.where(ErrorGroup.last_user.ilike(f"%{username.strip()}%"))
    if device_id and device_id.strip():
        stmt = stmt.where(ErrorGroup.last_device_id.ilike(f"%{device_id.strip()}%"))
    if app_version and app_version.strip():
        stmt = stmt.where(ErrorGroup.last_app_version.ilike(f"%{app_version.strip()}%"))
    stmt = stmt.order_by(ErrorGroup.resolved_at.is_not(None), ErrorGroup.last_seen_at.desc())
    limit = max(1, min(int(limit or 100), 5000))
    return [error_group_dict(group) for group in db.scalars(stmt.limit(limit)).all()]


def get_error_group(db, group_id: str, events_limit: int = 100) -> dict | None:
    group = _find_group(db, group_id)
    if group is None:
        return None
    events = db.scalars(select(ErrorEvent).where(ErrorEvent.group_id == group.id)
                        .order_by(ErrorEvent.created_at.desc()).limit(max(1, min(events_limit, 500)))).all()
    return {**error_group_dict(group), "events": [error_event_dict(event) for event in events]}


def resolve_error_group(db, group_id: str, *, resolved: bool, actor_id: str, note: str | None = None) -> dict | None:
    group = _find_group(db, group_id)
    if group is None:
        return None
    old = {"resolved": group.resolved_at is not None, "resolved_by": group.resolved_by,
           "resolution_note": group.resolution_note}
    if resolved:
        group.resolved_at = utcnow()
        group.resolved_by = actor_id
        group.resolution_note = (note or "").strip() or None
    else:
        group.resolved_at = None
        group.resolved_by = None
        group.resolution_note = None
    new = {"resolved": group.resolved_at is not None, "resolved_by": group.resolved_by,
           "resolution_note": group.resolution_note}
    return {"group": group, "old": old, "new": new}


def slowest_requests(db, *, limit: int | None = None, hours: int | None = 24,
                     min_duration_ms: int | None = None) -> dict:
    """Rank recorded slow requests by server-side duration, newest first on a tie.

    The error monitor writes every request slower than ``slow_request_ms`` as an
    ErrorEvent with source='slow'. This view exposes the slowest individual
    requests and a per-path aggregate so administrators can find the bottleneck.
    """
    conditions = [ErrorEvent.source == "slow", ErrorEvent.duration_ms.is_not(None)]
    if hours and hours > 0:
        conditions.append(ErrorEvent.created_at >= utcnow() - timedelta(hours=hours))
    if min_duration_ms is not None and min_duration_ms > 0:
        conditions.append(ErrorEvent.duration_ms >= min_duration_ms)
    resolved_limit = max(1, min(int(limit or settings.slow_request_top_default), 100))
    rows = db.scalars(select(ErrorEvent).where(*conditions)
                      .order_by(ErrorEvent.duration_ms.desc(), ErrorEvent.created_at.desc())
                      .limit(resolved_limit)).all()
    grouped_rows = db.execute(
        select(ErrorEvent.method, ErrorEvent.path, func.count(ErrorEvent.id).label("hits"),
               func.max(ErrorEvent.duration_ms).label("max_duration_ms"),
               func.avg(ErrorEvent.duration_ms).label("avg_duration_ms"))
        .where(*conditions)
        .group_by(ErrorEvent.method, ErrorEvent.path)
        .order_by(func.max(ErrorEvent.duration_ms).desc(), func.count(ErrorEvent.id).desc())
        .limit(resolved_limit)
    ).all()
    total = db.scalar(select(func.count(ErrorEvent.id)).where(*conditions)) or 0
    return {
        "threshold_ms": settings.slow_request_ms,
        "window_hours": hours,
        "min_duration_ms": min_duration_ms,
        "total_slow": int(total),
        "items": [error_event_dict(event) for event in rows],
        "by_path": [{"method": method, "path": path, "count": int(hits),
                     "max_duration_ms": int(max_ms or 0), "avg_duration_ms": round(float(avg_ms or 0), 1)}
                    for method, path, hits, max_ms, avg_ms in grouped_rows],
    }


def recent_errors(limit: int = 200) -> list[dict]:
    """Latest individual error events (kept for older callers)."""
    try:
        with SessionLocal() as db:
            events = db.scalars(select(ErrorEvent).order_by(ErrorEvent.created_at.desc())
                                .limit(max(1, min(limit, 1000)))).all()
            return [error_event_dict(event) for event in events]
    except Exception:  # noqa: BLE001 - fall back to the legacy file if the table is unavailable
        rows = []
        for line in _tail_lines(error_log_path(), max(1, min(limit, 1000))):
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return list(reversed(rows))
