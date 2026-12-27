"""Small in-process TTL cache for expensive read-only reports.

Any database commit clears the cache in this process, so a change made through
the API is visible immediately. TTL limits staleness when another worker
process changes the database. Commits also clear the shared precomputed report
summaries in the system database, so all workers see the change immediately.
"""
from __future__ import annotations

from copy import deepcopy
from threading import Lock
from time import monotonic

from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.core.config import settings


class TTLCache:
    def __init__(self, ttl_seconds: int = 15, max_items: int = 128):
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.max_items = max(1, int(max_items))
        self._items: dict[tuple, tuple[float, object]] = {}
        self._lock = Lock()

    def get(self, key):
        if self.ttl_seconds <= 0:
            return None
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= monotonic():
                self._items.pop(key, None)
                return None
            return deepcopy(value)

    def set(self, key, value) -> None:
        if self.ttl_seconds <= 0:
            return
        with self._lock:
            if len(self._items) >= self.max_items and key not in self._items:
                # Drop the entry closest to expiry (cheap eviction for a small cache).
                oldest = min(self._items, key=lambda item: self._items[item][0])
                self._items.pop(oldest, None)
            self._items[key] = (monotonic() + self.ttl_seconds, deepcopy(value))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


report_cache = TTLCache(settings.report_cache_seconds)


def _clear_persisted_summaries(session) -> None:
    """Delete precomputed summaries from this system database after a write commit."""
    try:
        bind = session.get_bind()
        if bind is None:
            return
        with bind.begin() as connection:
            connection.execute(text("DELETE FROM report_summaries"))
    except Exception:
        # The table may not exist yet (for example in the main registry database).
        pass


@event.listens_for(Session, "after_commit")
def _clear_report_cache_on_commit(session) -> None:
    report_cache.clear()
    if session.info.get("skip_report_summary_invalidation"):
        return
    _clear_persisted_summaries(session)
