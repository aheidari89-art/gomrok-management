"""In-memory sliding-window rate limiter.

The service runs as one process, so a small in-memory window is enough and needs no
external store. Each client key (an IP address) gets its own bucket of timestamps.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque


# Expensive actions get their own stricter budget, so a client cannot make the
# service busy with repeated backups, exports or external AI calls.
HEAVY_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/api/admin/backup"): "backup",
    ("POST", "/api/admin/backups/run"): "backup",
    ("POST", "/api/accounting/export"): "accounting_export",
    ("GET", "/api/reports/export.xlsx"): "report_export",
    ("GET", "/api/reports/export.pdf"): "report_export",
    ("GET", "/api/reports/bank-accounts/export.xlsx"): "report_export",
    ("GET", "/api/reports/bank-accounts/export.pdf"): "report_export",
    ("GET", "/api/audit-logs/export"): "audit_export",
    ("POST", "/api/admin/ai-diagnose"): "ai_diagnose",
}
HEAVY_BUCKETS: tuple[str, ...] = tuple(sorted(set(HEAVY_ROUTES.values())))


def heavy_route_bucket(method: str, path: str) -> str | None:
    """Name the strict bucket for an expensive route, or None for a normal one."""
    return HEAVY_ROUTES.get((method.upper(), path.rstrip("/")))


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0, clock=time.monotonic):
        self.limit = int(limit)
        self.window = float(window_seconds)
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._last_cleanup = self.clock()

    def allow(self, key: str) -> bool:
        """Record one request for this key and say if it is inside the limit."""
        if self.limit <= 0:
            return True
        now = self.clock()
        cutoff = now - self.window
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(now)
            # Drop buckets that went idle, so a long-running process does not grow forever.
            if now - self._last_cleanup > self.window:
                for stale in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
                    self._hits.pop(stale, None)
                self._last_cleanup = now
            return True

    def retry_after(self, key: str) -> int:
        """Seconds until the oldest request in this window leaves it."""
        with self._lock:
            bucket = self._hits.get(key)
            if not bucket:
                return 1
            return max(1, math.ceil(self.window - (self.clock() - bucket[0])))
