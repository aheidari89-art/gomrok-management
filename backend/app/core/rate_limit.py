"""Rate limiters for the API.

Production uses Redis so every uvicorn worker and every system share the same
per-client counters. The PostgreSQL fixed-window limiter is the fallback when
Redis is not configured or temporarily fails; local SQLite/test runs use the
in-memory sliding-window limiter.
"""
from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections import deque

import jwt

from app.core.config import settings


# Expensive actions get their own stricter budget, so a client cannot make the
# service busy with repeated backups, exports or external AI calls.
HEAVY_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/api/admin/backup"): "backup",
    ("POST", "/api/admin/backups/run"): "backup",
    ("POST", "/api/admin/backup/restore"): "backup",
    ("POST", "/api/admin/backups/restore"): "backup",
    ("POST", "/api/accounting/export"): "accounting_export",
    ("GET", "/api/reports/export.xlsx"): "report_export",
    ("GET", "/api/reports/export.pdf"): "report_export",
    ("GET", "/api/reports/bank-accounts/export.xlsx"): "report_export",
    ("GET", "/api/reports/bank-accounts/export.pdf"): "report_export",
    ("GET", "/api/audit-logs/export"): "audit_export",
    ("POST", "/api/admin/ai-diagnose"): "ai_diagnose",
}
HEAVY_BUCKETS: tuple[str, ...] = tuple(sorted(set(HEAVY_ROUTES.values())))
_SCOPE_CLEAN_RE = re.compile(r"[^a-z0-9_.-]+")

log = logging.getLogger("gomrok")


def heavy_route_bucket(method: str, path: str) -> str | None:
    """Name the strict bucket for an expensive route, or None for a normal one."""
    return HEAVY_ROUTES.get((method.upper(), path.rstrip("/")))


def request_rate_scope(request) -> str:
    """System scope for a rate-limit key, taken only from a signed access token.

    The X-System header is not trusted here: before login a caller could change it
    on every request to mint a fresh bucket for password guessing. Anonymous
    endpoints therefore use one shared ``default`` scope per client IP.
    """
    authorization = request.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        if token:
            try:
                payload = jwt.decode(
                    token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm],
                    options={"verify_exp": False},
                )
                if payload.get("typ") == "access" and payload.get("sys"):
                    raw = str(payload["sys"]).strip().lower()
                    clean = _SCOPE_CLEAN_RE.sub("_", raw)[:64]
                    if clean:
                        return f"system:{clean}"
            except Exception:  # noqa: BLE001 - invalid tokens are rejected later by auth
                pass
    return "default"


def request_rate_limit_key(request, ip: str) -> str:
    """Per-system, per-client key used by every worker and every limiter bucket."""
    return f"{request_rate_scope(request)}:{ip}"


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


class DatabaseRateLimiter:
    """Fixed-window limiter shared by API workers through the database.

    Fallback when Redis is not configured or temporarily unavailable. Uses the
    main system database so it works without a separate cache service.
    """

    def __init__(self, limit: int, window_seconds: float = 60.0, clock=time.time,
                 session_factory=None, bucket: str = "api"):
        self.limit = int(limit)
        self.window = float(window_seconds)
        self.clock = clock
        self._session_factory = session_factory
        self.bucket = bucket[:60]
        self._last_cleanup = self.clock()
        self._cleanup_lock = threading.Lock()

    def _factory(self):
        if self._session_factory is not None:
            return self._session_factory
        from app.db.session import SessionLocal
        return SessionLocal

    def allow(self, key: str) -> bool:
        if self.limit <= 0:
            return True
        from sqlalchemy import case, delete, select
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        from app.models import ApiRateLimit

        key = str(key)[:200]
        now = float(self.clock())
        window_id = int(now // self.window)
        try:
            with self._factory()() as db:
                dialect = db.get_bind().dialect.name
                if dialect in {"postgresql", "sqlite"}:
                    insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert
                    stmt = insert_fn(ApiRateLimit).values(
                        bucket=self.bucket, key=key, window_id=window_id, hits=1)
                    stmt = stmt.on_conflict_do_update(
                        index_elements=["bucket", "key"],
                        set_={"hits": case((ApiRateLimit.window_id == window_id, ApiRateLimit.hits + 1), else_=1),
                              "window_id": window_id}).returning(ApiRateLimit.hits)
                    hits = int(db.execute(stmt).scalar_one() or 0)
                    db.commit()
                else:  # pragma: no cover - other databases are not used by this service
                    row = db.get(ApiRateLimit, (self.bucket, key))
                    if row is None:
                        row = ApiRateLimit(bucket=self.bucket, key=key, window_id=window_id, hits=1)
                        db.add(row)
                    elif row.window_id != window_id:
                        row.window_id = window_id
                        row.hits = 1
                    else:
                        row.hits += 1
                    db.commit()
                    hits = row.hits
                if now - self._last_cleanup >= self.window:
                    with self._cleanup_lock:
                        if now - self._last_cleanup >= self.window:
                            db.execute(delete(ApiRateLimit).where(ApiRateLimit.window_id < window_id - 1))
                            db.commit()
                            self._last_cleanup = now
                return hits <= self.limit
        except Exception:  # noqa: BLE001 - keep the API available when the limiter store fails
            log.warning("shared rate-limit store failed; request allowed", exc_info=True)
            return True

    def retry_after(self, key: str) -> int:
        now = float(self.clock())
        window_id = int(now // self.window)
        return max(1, math.ceil(self.window - (now - window_id * self.window)))


def create_redis_client(url: str, timeout_seconds: float = 1.0):
    """Build one shared redis-py client (connection pool) for all limiter buckets."""
    try:
        import redis
    except ImportError as exc:  # pragma: no cover - requirements installs redis
        raise RuntimeError("بسته redis نصب نشده است") from exc
    timeout = max(0.1, float(timeout_seconds or 1.0))
    return redis.Redis.from_url(
        url, socket_connect_timeout=timeout, socket_timeout=timeout,
        socket_keepalive=True, health_check_interval=30,
    )


class RedisRateLimiter:
    """Fixed-window limiter shared by every API worker and every system in Redis.

    One atomic Lua script increments the current window counter and sets its
    expiry. The window id comes from Redis TIME, so worker clocks do not need to
    agree. Keys include the system scope from the access token, so systems
    share one Redis instance without sharing each other's client budgets.
    """

    ALLOW_SCRIPT = """
local now = redis.call('TIME')
local now_ms = tonumber(now[1]) * 1000 + math.floor(tonumber(now[2]) / 1000)
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local window_id = math.floor(now_ms / window_ms)
local key = KEYS[1] .. ':' .. tostring(window_id)
local hits = redis.call('INCR', key)
if hits == 1 then
  redis.call('PEXPIRE', key, window_ms * 2)
end
local retry_ms = window_ms - (now_ms - window_id * window_ms)
if hits <= limit then
  return {1, retry_ms}
end
return {0, retry_ms}
"""

    def __init__(self, limit: int, window_seconds: float = 60.0, *,
                 client=None, redis_url: str = "", bucket: str = "api",
                 prefix: str = "gomrok:rate_limit", fallback=None,
                 timeout_seconds: float = 1.0, failure_backoff_seconds: float = 5.0,
                 clock=time.monotonic):
        self.limit = int(limit)
        self.window = float(window_seconds)
        self.bucket = bucket[:60]
        self.prefix = (prefix or "gomrok:rate_limit").strip().rstrip(":") or "gomrok:rate_limit"
        self._client = client
        self._redis_url = redis_url
        self._timeout = timeout_seconds
        self._fallback = fallback
        self._failure_backoff = max(0.0, float(failure_backoff_seconds))
        self._redis_retry_at = 0.0
        self._clock = clock
        self._retry: dict[str, tuple[float, int]] = {}
        self._lock = threading.Lock()
        self._last_error_log = 0.0

    def _shared_client(self):
        if self._client is None:
            if not self._redis_url:
                raise RuntimeError("REDIS_URL تنظیم نشده است")
            self._client = create_redis_client(self._redis_url, self._timeout)
        return self._client

    def redis_key(self, key: str) -> str:
        return f"{self.prefix}:{self.bucket}:{str(key)[:200]}"

    def _remember_retry(self, key: str, retry_seconds: int) -> None:
        """Keep Retry-After only for denied keys, so allowed traffic stores nothing."""
        now = self._clock()
        with self._lock:
            if len(self._retry) >= 4096:
                self._retry = {k: v for k, v in self._retry.items() if v[0] > now}
                if len(self._retry) >= 4096:
                    self._retry.pop(next(iter(self._retry)), None)
            self._retry[str(key)[:200]] = (now + self.window, max(1, int(retry_seconds)))

    def _use_fallback(self, key: str) -> bool:
        if self._fallback is None:
            return True
        allowed = bool(self._fallback.allow(key))
        if not allowed:
            self._remember_retry(key, self._fallback.retry_after(key))
        return allowed

    def allow(self, key: str) -> bool:
        if self.limit <= 0:
            return True
        key = str(key)[:200]
        now = self._clock()
        if now < self._redis_retry_at:
            return self._use_fallback(key)
        try:
            result = self._shared_client().eval(
                self.ALLOW_SCRIPT, 1, self.redis_key(key), int(self.window * 1000), self.limit)
            allowed = bool(int(result[0]))
            if not allowed:
                retry_ms = int(result[1]) if len(result) > 1 else int(self.window * 1000)
                self._remember_retry(key, max(1, math.ceil(retry_ms / 1000)))
            return allowed
        except Exception:  # noqa: BLE001 - keep the API available when Redis fails
            self._redis_retry_at = now + self._failure_backoff
            if now - self._last_error_log >= 60:
                self._last_error_log = now
                log.warning("Redis rate-limit store failed; using fallback", exc_info=True)
            return self._use_fallback(key)

    def retry_after(self, key: str) -> int:
        key = str(key)[:200]
        now = self._clock()
        with self._lock:
            item = self._retry.get(key)
            if item and item[0] > now:
                return item[1]
        clock_now = time.time()
        return max(1, math.ceil(self.window - (clock_now % self.window)))

    def ping(self) -> bool:
        """Readiness probe for the Redis limiter store."""
        try:
            return bool(self._shared_client().ping())
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        client = self._client
        if client is not None and hasattr(client, "close"):
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
