"""PostgreSQL advisory locks shared by API workers and background loops.

SQLite (development/tests/desktop) runs in one process here, so the helpers act as
no-ops and yield True. On PostgreSQL the lock is cluster-wide, which keeps startup
migrations and recurring background work single-run when several workers run.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text

STARTUP_LOCK_ID = 7426001
AUTO_BACKUP_LOCK_ID = 7426002
JOB_WORKER_LOCK_ID = 7426003


@contextmanager
def advisory_lock(engine, lock_id: int, wait: bool = True) -> Iterator[bool]:
    """Yield True when this process owns the advisory lock; False if another does."""
    if engine is None or engine.dialect.name != "postgresql":
        yield True
        return
    connection = engine.connect()
    acquired = False
    try:
        function = "pg_advisory_lock" if wait else "pg_try_advisory_lock"
        result = connection.execute(text(f"SELECT {function}(:lock_id)"), {"lock_id": lock_id})
        acquired = bool(result.scalar()) if not wait else True
        connection.commit()
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": lock_id})
                connection.commit()
    finally:
        connection.close()
