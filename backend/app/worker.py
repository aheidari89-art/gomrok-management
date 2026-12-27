"""Dedicated background worker process.

Run with ``python -m app.worker``. It owns the automatic-backup loop and the
heavy-export queue. PostgreSQL advisory locks still keep both single-run if more
than one worker process starts.
"""
from __future__ import annotations

import logging
import signal
import threading
import time

from app.db.session import SessionLocal
from app.services.backup import start_auto_backup_loop
from app.services.jobs import start_job_loop

log = logging.getLogger("gomrok.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop = threading.Event()

    def handle_signal(_signum, _frame):
        stop.set()

    for name in ("SIGTERM", "SIGINT"):
        value = getattr(signal, name, None)
        if value is not None:
            try:
                signal.signal(value, handle_signal)
            except (ValueError, OSError):  # pragma: no cover - non-main thread/Windows without a console
                pass

    stop_backups = start_auto_backup_loop(SessionLocal)
    stop_jobs = start_job_loop(SessionLocal)
    log.info("background worker started")
    try:
        while not stop.is_set():
            stop.wait(1)
    finally:
        stop_backups.set()
        stop_jobs.set()
        time.sleep(0.5)


if __name__ == "__main__":
    main()
