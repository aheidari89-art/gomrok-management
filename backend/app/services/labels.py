"""Per-system editable titles (labels) with safe defaults.

Every system database has its own ``system_labels`` table. Rows store the current value and are
seeded with the defaults. Text that contains a default title is localized in one pass so custom
titles apply the same way in screens, messages, Excel and PDF outputs.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SystemLabel, utcnow

MAX_LABEL_LENGTH = 120
_UNSAFE_LABEL = re.compile(r"[<>\x00-\x1f\x7f]")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
DEFAULT_LABELS: dict[str, str] = {
    "truck": "تریلی",
    "case": "پرونده",
    "driver": "راننده",
    "owner": "صاحب بار",
    "cargo": "محموله",
    "expense": "هزینه",
    "receipt": "واریزی",
    "bank_account": "حساب بانکی",
    "declaration": "اظهارنامه",
}

_current_labels: ContextVar[dict[str, str] | None] = ContextVar("current_labels", default=None)


def _safe_label(key: str, value: str | None) -> str:
    """Return a stored label only when it is safe for HTML, PDF and Excel output."""
    text = ("" if value is None else str(value)).strip()
    if (not text or len(text) > MAX_LABEL_LENGTH or _UNSAFE_LABEL.search(text)
            or text.startswith(_FORMULA_PREFIXES)):
        return DEFAULT_LABELS[key]
    return text


def load_labels(db: Session) -> dict[str, str]:
    """Current labels of one system: stored values merged over the defaults."""
    rows = db.scalars(select(SystemLabel)).all()
    stored = {row.key: row.value for row in rows if row.key in DEFAULT_LABELS}
    return {key: _safe_label(key, stored.get(key)) for key in DEFAULT_LABELS}


def ensure_system_labels(db: Session) -> bool:
    """Insert a default row for every label that is missing. Returns True when rows were added."""
    existing = set(db.scalars(select(SystemLabel.key)).all())
    added = False
    for key, value in DEFAULT_LABELS.items():
        if key not in existing:
            db.add(SystemLabel(key=key, value=value))
            added = True
    if added:
        db.flush()
    return added


def labels_payload(db: Session) -> dict:
    labels = load_labels(db)
    return {
        "labels": labels,
        "defaults": dict(DEFAULT_LABELS),
        "items": [
            {"key": key, "value": labels[key], "default_value": default,
             "customized": labels[key] != default}
            for key, default in DEFAULT_LABELS.items()
        ],
    }


def save_system_labels(db: Session, updates: dict[str, str], updated_by: str | None = None) -> dict[str, str]:
    """Validate and store the given label changes, then return all current labels."""
    unknown = [key for key in updates if key not in DEFAULT_LABELS]
    if unknown:
        raise HTTPException(422, f"عنوان نامعتبر: {', '.join(unknown)}")
    existing = {row.key: row for row in db.scalars(select(SystemLabel)).all()}
    for key, raw in updates.items():
        value = ("" if raw is None else str(raw)).strip()
        if len(value) > MAX_LABEL_LENGTH:
            raise HTTPException(422, f"عنوان «{DEFAULT_LABELS[key]}» حداکثر {MAX_LABEL_LENGTH} نویسه باشد")
        if _UNSAFE_LABEL.search(value) or value.startswith(_FORMULA_PREFIXES):
            raise HTTPException(422, f"عنوان «{DEFAULT_LABELS[key]}» شامل نویسه غیرمجاز است")
        value = value or DEFAULT_LABELS[key]
        row = existing.get(key)
        if row is None:
            db.add(SystemLabel(key=key, value=value, updated_by=updated_by, updated_at=utcnow()))
        else:
            row.value = value
            row.updated_by = updated_by
            row.updated_at = utcnow()
    db.flush()
    return load_labels(db)


@lru_cache(maxsize=128)
def _replacement_pattern(pairs: tuple[tuple[str, str], ...]) -> tuple[re.Pattern[str], dict[str, str]]:
    ordered = sorted(pairs, key=lambda item: len(item[0]), reverse=True)
    pattern = re.compile("|".join(re.escape(default) for default, _custom in ordered))
    return pattern, dict(ordered)


def localize_text(text: str, labels: dict[str, str] | None) -> str:
    """Replace default titles in one pass with the system's custom titles."""
    if not text or not labels:
        return text
    pairs = tuple(sorted(
        (default, labels.get(key) or default)
        for key, default in DEFAULT_LABELS.items()
        if labels.get(key) and labels.get(key) != default
    ))
    if not pairs:
        return text
    pattern, mapping = _replacement_pattern(pairs)
    return pattern.sub(lambda match: mapping[match.group(0)], text)


@contextmanager
def use_labels(db: Session):
    """Temporarily localize text built by PDF/report helpers with this system's labels."""
    token = _current_labels.set(load_labels(db))
    try:
        yield
    finally:
        _current_labels.reset(token)


def localize_current(value) -> str:
    if value is None:
        return ""
    text = str(value)
    labels = _current_labels.get()
    return localize_text(text, labels) if labels else text
