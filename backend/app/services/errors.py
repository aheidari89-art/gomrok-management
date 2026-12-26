"""Database error monitor: groups repeated errors and keeps one event per occurrence.

Server errors, client errors, sync failures and slow requests are stored in
error_groups/error_events. If the database itself is unavailable, the entry is
appended to the legacy errors.jsonl file so the failure is not lost.
"""
from __future__ import annotations

import hashlib
import json
import platform
import re
import threading
from datetime import timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import ErrorEvent, ErrorGroup, utcnow

MAX_KEEP = 500
ERROR_SOURCES = ("server", "app", "sync", "slow")
_lock = threading.Lock()
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_NUMBER_RE = re.compile(r"\b\d{3,}\b")


@lru_cache(maxsize=1)
def _default_system_info() -> str:
    return f"{platform.system()} {platform.release()} ({platform.machine()}) / Python {platform.python_version()}"[:300]


def error_log_path() -> Path:
    path = Path(settings.export_dir).parent / "errors.jsonl"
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


def _append_legacy_file(entry: dict) -> None:
    try:
        with _lock:
            file = error_log_path()
            lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
            lines = (lines + [json.dumps(entry, ensure_ascii=False)])[-MAX_KEEP:]
            file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def record_error(source: str, message: str, detail: str = "", path: str = "", user: str | None = None, *,
                 user_id: str | None = None, system_info: str | None = None, device_id: str | None = None,
                 app_version: str | None = None, method: str | None = None, status_code: int | None = None,
                 duration_ms: int | None = None, user_agent: str | None = None, sync_info: Any = None,
                 context: Any = None, system_id: str | None = None) -> str:
    """Record one error occurrence and return its short tracking code."""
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
    for _attempt in range(2):
        try:
            if system_id:
                from app.services.tenancy import session_factory_for_system_id
                session_factory = session_factory_for_system_id(system_id)
            else:
                session_factory = SessionLocal
            with session_factory() as db:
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
                group.source = source
                group.message = message
                group.path = path
                group.occurrence_count = int(group.occurrence_count or 0) + 1
                group.last_seen_at = now
                group.last_ref = ref
                group.last_user = user
                group.last_user_id = user_id
                group.last_device_id = device_id
                group.last_app_version = app_version
                group.last_system_info = system_info
                # A new occurrence after "resolved" reopens the group so the admin sees the regression.
                if group.resolved_at is not None:
                    group.resolved_at = None
                    group.resolved_by = None
                    group.resolution_note = None
                db.add(ErrorEvent(
                    id=str(uuid4()), ref=ref, group_id=group.id, source=source, message=message,
                    detail=detail or None, path=path, method=method, status_code=status_code,
                    duration_ms=duration_ms, user_id=user_id, username=user, system_info=system_info,
                    device_id=device_id, app_version=app_version,
                    user_agent=(user_agent or None) and user_agent[:300], sync_info=sync_text,
                    context_json=context_text, created_at=now,
                ))
                db.commit()
            return ref
        except IntegrityError:
            continue
        except Exception:  # noqa: BLE001 - error logging must never break the request
            break
    _append_legacy_file(entry)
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


def recent_errors(limit: int = 200) -> list[dict]:
    """Latest individual error events (kept for older callers)."""
    try:
        with SessionLocal() as db:
            events = db.scalars(select(ErrorEvent).order_by(ErrorEvent.created_at.desc())
                                .limit(max(1, min(limit, 1000)))).all()
            return [error_event_dict(event) for event in events]
    except Exception:  # noqa: BLE001 - fall back to the legacy file if the table is unavailable
        file = error_log_path()
        if not file.exists():
            return []
        rows = []
        for line in file.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return list(reversed(rows))
