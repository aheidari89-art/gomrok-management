"""Audit log retention policy and archive status.

Audit rows are append-only: database triggers block UPDATE and DELETE. This service
never deletes a row. It stores how long rows must stay in the live database for quick
access, and it reports how many rows are older than that window so an administrator
can export them to an archive file before any manual database maintenance.
"""
from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import func, select

from app.models import AppSetting, AuditLog, utcnow

DEFAULT_RETENTION_DAYS = 730
SETTING_KEY = "audit_retention"


def get_retention(db) -> dict:
    row = db.get(AppSetting, SETTING_KEY)
    data = {}
    if row:
        try:
            data = json.loads(row.value)
        except (TypeError, ValueError):
            data = {}
    try:
        days = int(data.get("retention_days", DEFAULT_RETENTION_DAYS))
    except (TypeError, ValueError):
        days = DEFAULT_RETENTION_DAYS
    return {"retention_days": days, "updated_at": data.get("updated_at")}


def save_retention(db, days: int) -> dict:
    merged = {"retention_days": int(days), "updated_at": utcnow().isoformat()}
    row = db.get(AppSetting, SETTING_KEY)
    text = json.dumps(merged, ensure_ascii=False)
    if row:
        row.value = text
        row.updated_at = utcnow()
    else:
        db.add(AppSetting(key=SETTING_KEY, value=text, updated_at=utcnow()))
    return merged


def retention_status(db) -> dict:
    cfg = get_retention(db)
    cutoff = utcnow() - timedelta(days=cfg["retention_days"])
    total = db.scalar(select(func.count()).select_from(AuditLog)) or 0
    older = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.created_at < cutoff)) or 0
    oldest = db.scalar(select(func.min(AuditLog.created_at)))
    newest = db.scalar(select(func.max(AuditLog.created_at)))
    return {
        "retention_days": cfg["retention_days"],
        "updated_at": cfg["updated_at"],
        "cutoff": cutoff,
        "total": total,
        "oldest": oldest,
        "newest": newest,
        "older_than_policy": older,
        "archival_due": older > 0,
    }
