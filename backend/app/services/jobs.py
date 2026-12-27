"""Database-backed queue for heavy exports, safe with several API workers.

Each system database owns its queue rows. A worker claims one row with
``FOR UPDATE SKIP LOCKED`` (PostgreSQL), so two workers never build the same
export. Background polling is guarded by a PostgreSQL advisory lock, so at most
one process is the active worker and another takes over if it stops.
"""
from __future__ import annotations

import json
import logging
import threading
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.core.db_lock import JOB_WORKER_LOCK_ID, advisory_lock
from app.models import ExportJob, utcnow

log = logging.getLogger("gomrok")
HANDLERS = ("accounting_export",)


def job_dict(job: ExportJob) -> dict:
    result: dict = {}
    if job.result:
        try:
            result = json.loads(job.result)
        except (TypeError, ValueError):
            result = {}
    batch_id = result.get("batch_id")
    return {
        "id": job.id, "kind": job.kind, "status": job.status,
        "batch_id": batch_id, "batch_number": result.get("batch_number"),
        "archive_sha256": result.get("archive_sha256"),
        "error": job.error, "attempts": job.attempts,
        "created_at": job.created_at, "started_at": job.started_at, "finished_at": job.finished_at,
        "download_url": f"/api/accounting/export/jobs/{job.id}/download" if job.status == "DONE" and batch_id else None,
    }


def enqueue_job(db, kind: str, payload: dict, user, idempotency_key: str | None = None) -> tuple[ExportJob, bool]:
    """Add a job to the current system's queue. Returns (job, created)."""
    if kind not in HANDLERS:
        raise HTTPException(422, "نوع کار خروجی نامعتبر است")
    normalized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if idempotency_key:
        existing = db.scalar(select(ExportJob).where(ExportJob.idempotency_key == idempotency_key))
        if existing:
            if existing.kind != kind or existing.payload != normalized:
                raise HTTPException(409, "این کلید Idempotency قبلاً برای درخواست دیگری استفاده شده است")
            return existing, False
    job = ExportJob(id=str(uuid4()), kind=kind, status="PENDING", payload=normalized,
                    idempotency_key=idempotency_key, created_by=user.id, created_at=utcnow())
    db.add(job)
    try:
        db.commit()
    except Exception:
        db.rollback()
        if idempotency_key:
            existing = db.scalar(select(ExportJob).where(ExportJob.idempotency_key == idempotency_key))
            if existing:
                return existing, False
        raise
    db.refresh(job)
    return job, True


def claim_next_job(db) -> ExportJob | None:
    """Atomically move the oldest pending job to RUNNING."""
    stmt = (select(ExportJob).where(ExportJob.status == "PENDING")
            .order_by(ExportJob.created_at.asc()).limit(1).with_for_update(skip_locked=True))
    job = db.scalar(stmt)
    if job is None:
        return None
    job.status = "RUNNING"
    job.attempts = (job.attempts or 0) + 1
    job.started_at = utcnow()
    db.commit()
    return job


def _error_text(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        detail = exc.detail
        text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        return text[:2000]
    return f"{type(exc).__name__}: {exc}"[:2000]


def _execute_handler(db, job: ExportJob) -> dict:
    if job.kind == "accounting_export":
        from app.api.router import execute_accounting_export_job
        return execute_accounting_export_job(db, job)
    raise RuntimeError(f"نوع کار ناشناخته: {job.kind}")


def process_pending_jobs(session_factory, system: dict | None = None, limit: int = 10) -> int:
    """Process up to ``limit`` pending jobs of one system database."""
    from app.services.tenancy import set_request_system
    processed = 0
    for _ in range(max(1, limit)):
        with session_factory() as db:
            if system is not None:
                set_request_system(None, db, system)
            job = claim_next_job(db)
            if job is None:
                break
            job_id = job.id
            try:
                result = _execute_handler(db, job) or {}
                current = db.get(ExportJob, job_id)
                if current is not None:
                    current.status = "DONE"
                    current.result = json.dumps(result, ensure_ascii=False)
                    current.error = None
                    current.finished_at = utcnow()
                    db.commit()
            except Exception as exc:  # noqa: BLE001 - one bad job must not stop the queue
                db.rollback()
                current = db.get(ExportJob, job_id)
                if current is not None:
                    current.status = "FAILED"
                    current.error = _error_text(exc)
                    current.finished_at = utcnow()
                    db.commit()
                log.exception("export job %s failed", job_id)
            processed += 1
    return processed


def _tenant_systems(session_factory) -> list[dict]:
    from app.models import AppSystem
    from app.services.tenancy import system_info_from_row
    with session_factory() as db:
        rows = db.scalars(select(AppSystem).where(
            AppSystem.is_default.is_(False)).order_by(AppSystem.slug)).all()
        return [system_info_from_row(row) for row in rows]


def run_all_pending_jobs(session_factory) -> int:
    """Poll the main queue and every tenant queue once."""
    from app.db.session import make_engine, make_session_factory
    from app.services.tenancy import session_factory_for_system_id
    total = 0
    for system in [None, *_tenant_systems(session_factory)]:
        engine = None
        try:
            if system is None:
                factory = session_factory
            else:
                try:
                    factory = session_factory_for_system_id(system["id"])
                except HTTPException:
                    engine = make_engine(system["database_url"])
                    factory = make_session_factory(engine)
            total += process_pending_jobs(factory, system)
        except Exception:  # noqa: BLE001 - one broken system must not stop other queues
            log.exception("export queue poll failed for system %s", system["slug"] if system else "default")
        finally:
            if engine is not None:
                engine.dispose()
    return total


def start_job_loop(session_factory, check_every_seconds: int = 2) -> threading.Event:
    stop = threading.Event()
    engine = getattr(session_factory, "kw", {}).get("bind")

    def loop():
        while not stop.is_set():
            try:
                with advisory_lock(engine, JOB_WORKER_LOCK_ID, wait=False) as leader:
                    if not leader:
                        stop.wait(max(2, check_every_seconds))
                        continue
                    while not stop.is_set():
                        processed = run_all_pending_jobs(session_factory)
                        if processed == 0:
                            stop.wait(check_every_seconds)
            except Exception:  # noqa: BLE001 - keep the worker alive
                log.exception("export job worker failed")
                stop.wait(check_every_seconds)

    threading.Thread(target=loop, name="export-jobs", daemon=True).start()
    return stop
