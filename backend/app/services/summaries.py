"""Precomputed report summaries shared between API workers.

The small in-process cache is checked first. On a miss the summary is read from the
system database, and computed only when neither cache has it. A write commit clears
both caches, so every worker serves fresh numbers after a change. Only compact JSON
summaries are stored; very large results are computed and returned without caching.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable

from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import ReportSummary, User, utcnow
from app.services.cache import report_cache


def _cache_key(db: Session, user: User, name: str, params: dict[str, Any]) -> str:
    system_id = str(db.info.get("system_id", "default"))
    raw = json.dumps({"system": system_id, "user": user.id, "role": user.role, "name": name,
                      "params": params}, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"{name[:40]}:{digest}"[:128]


def cached_summary(db: Session, name: str, user: User, params: dict[str, Any],
                   builder: Callable[[], Any]):
    """Return the cached summary or compute, store and return it."""
    ttl = max(0, int(settings.report_summary_seconds))
    if ttl <= 0:
        return builder()
    key = _cache_key(db, user, name, params)
    mem_key = ("report_summary", key)
    cached = report_cache.get(mem_key)
    if cached is not None:
        return cached
    now_epoch = int(time.time())
    row = db.get(ReportSummary, key)
    if row is not None and row.expires_epoch > now_epoch:
        try:
            value = json.loads(row.payload)
        except (TypeError, ValueError):
            value = None
        if value is not None:
            report_cache.set(mem_key, value)
            return value
    value = builder()
    try:
        payload = json.dumps(jsonable_encoder(value), ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return value
    max_bytes = max(0, int(settings.report_summary_max_bytes))
    if max_bytes and len(payload.encode("utf-8")) > max_bytes:
        return value
    try:
        if row is None:
            db.add(ReportSummary(cache_key=key, payload=payload, expires_epoch=now_epoch + ttl,
                                 updated_at=utcnow()))
        else:
            row.payload = payload
            row.expires_epoch = now_epoch + ttl
            row.updated_at = utcnow()
        db.info["skip_report_summary_invalidation"] = True
        db.commit()
    except SQLAlchemyError:
        db.rollback()
    finally:
        db.info.pop("skip_report_summary_invalidation", None)
    report_cache.set(mem_key, value)
    return value
