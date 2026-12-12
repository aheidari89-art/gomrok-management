"""Keeps the latest application errors in a small JSON-lines file so the admin can see them."""
from __future__ import annotations
import json
import threading
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.models import utcnow

MAX_KEEP = 500
_lock = threading.Lock()


def error_log_path() -> Path:
    path = Path(settings.export_dir).parent / "errors.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def record_error(source: str, message: str, detail: str = "", path: str = "", user: str | None = None) -> str:
    ref = uuid4().hex[:8].upper()
    entry = {"ref": ref, "at": utcnow().isoformat(), "source": source, "message": message[:500],
             "detail": detail[-4000:], "path": path[:300], "user": user}
    with _lock:
        file = error_log_path()
        lines = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
        lines = (lines + [json.dumps(entry, ensure_ascii=False)])[-MAX_KEEP:]
        file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ref


def recent_errors(limit: int = 200) -> list[dict]:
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
