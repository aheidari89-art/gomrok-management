"""Small in-process TTL cache for expensive read-only reports.

Any database commit clears the cache in this process, so a change made through
the API is visible immediately. TTL limits staleness when another worker
process changes the database.
"""
from __future__ import annotations

from copy import deepcopy
from threading import Lock
from time import monotonic

from sqlalchemy import event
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


@event.listens_for(Session, "after_commit")
def _clear_report_cache_on_commit(_session) -> None:
    report_cache.clear()
