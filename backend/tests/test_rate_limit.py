import jwt
from starlette.requests import Request

from app.core.config import settings
from app.core.rate_limit import (RedisRateLimiter, SlidingWindowLimiter, heavy_route_bucket,
                                 request_rate_limit_key, request_rate_scope)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_heavy_routes_are_named_by_method_and_path():
    assert heavy_route_bucket("GET", "/api/admin/backup") == "backup"
    assert heavy_route_bucket("post", "/api/accounting/export") == "accounting_export"
    assert heavy_route_bucket("POST", "/api/admin/ai-diagnose") == "ai_diagnose"
    assert heavy_route_bucket("GET", "/api/admin/backup/") == "backup"
    assert heavy_route_bucket("GET", "/api/health") is None
    # A normal request to the same path must not use the strict bucket.
    assert heavy_route_bucket("POST", "/api/admin/backup") is None


def test_allows_up_to_the_limit_then_blocks():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(3, 60, clock)
    assert [limiter.allow("a") for _ in range(3)] == [True, True, True]
    assert limiter.allow("a") is False
    # Another client keeps its own budget.
    assert limiter.allow("b") is True


def test_window_slides_and_retry_after_is_positive():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(1, 10, clock)
    assert limiter.allow("a")
    clock.now = 4
    assert limiter.allow("a") is False
    assert 1 <= limiter.retry_after("a") <= 10
    clock.now = 10  # the hit at t=0 has left the window
    assert limiter.allow("a") is True


def test_zero_limit_disables_the_limiter():
    limiter = SlidingWindowLimiter(0)
    assert all(limiter.allow("a") for _ in range(100))


def test_idle_keys_are_cleaned_up():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(5, 10, clock)
    for i in range(50):
        assert limiter.allow(f"k{i}")
    clock.now = 100
    assert limiter.allow("fresh")
    assert len(limiter._hits) <= 2


class FakeRedis:
    """Small stand-in for redis-py: emulates the atomic fixed-window script."""

    def __init__(self):
        self.now_ms = 120_000
        self.counters = {}
        self.fail = False
        self.pings = 0

    def eval(self, _script, _numkeys, key, window_ms, limit):
        if self.fail:
            raise RuntimeError("redis unavailable")
        window_ms = int(window_ms)
        window_id = self.now_ms // window_ms
        full_key = f"{key}:{window_id}"
        hits = self.counters.get(full_key, 0) + 1
        self.counters[full_key] = hits
        retry_ms = window_ms - (self.now_ms - window_id * window_ms)
        return [1 if hits <= int(limit) else 0, retry_ms]

    def ping(self):
        self.pings += 1
        if self.fail:
            raise RuntimeError("redis unavailable")
        return True

    def close(self):
        pass


def make_request(headers=None):
    raw = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/api/health",
                    "headers": raw, "query_string": b"", "client": ("203.0.113.5", 1234)})


def test_redis_rate_limiter_is_shared_between_workers_and_systems():
    redis = FakeRedis()
    first = RedisRateLimiter(2, 60, client=redis, bucket="api")
    second = RedisRateLimiter(2, 60, client=redis, bucket="api")
    key_a = "system:sys-a:203.0.113.5"
    key_b = "system:sys-b:203.0.113.5"
    assert first.allow(key_a) and second.allow(key_a)
    assert not first.allow(key_a) and not second.allow(key_a)
    assert second.allow(key_b)
    assert 1 <= first.retry_after(key_a) <= 60
    redis.now_ms += 60_000
    assert first.allow(key_a)
    assert first.allow("k")


def test_redis_rate_limiter_tracks_each_bucket_separately():
    redis = FakeRedis()
    normal = RedisRateLimiter(2, 60, client=redis, bucket="api")
    heavy = RedisRateLimiter(1, 60, client=redis, bucket="heavy:backup")
    assert normal.allow("default:203.0.113.5")
    assert heavy.allow("default:203.0.113.5")
    assert not heavy.allow("default:203.0.113.5")
    assert normal.allow("default:203.0.113.5")


def test_request_scope_uses_signed_token_system_not_header():
    token_a = jwt.encode({"sub": "u", "sid": "s", "sys": "sys-a", "typ": "access"},
                         settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    token_b = jwt.encode({"sub": "u", "sid": "s", "sys": "sys-b", "typ": "access"},
                         settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    assert request_rate_scope(make_request({"Authorization": f"Bearer {token_a}"})) == "system:sys-a"
    key_a = request_rate_limit_key(make_request({"Authorization": f"Bearer {token_a}"}), "203.0.113.5")
    key_b = request_rate_limit_key(make_request({"Authorization": f"Bearer {token_b}"}), "203.0.113.5")
    assert key_a == "system:sys-a:203.0.113.5"
    assert key_a != key_b
    # Unauthenticated requests cannot mint a new bucket by changing X-System.
    assert request_rate_limit_key(make_request({"X-System": "other"}), "203.0.113.5") == "default:203.0.113.5"
    assert request_rate_limit_key(make_request({"Authorization": "Bearer invalid"}), "203.0.113.5") == "default:203.0.113.5"


def test_redis_rate_limiter_falls_back_when_redis_fails():
    fallback = SlidingWindowLimiter(1)
    limiter = RedisRateLimiter(1, 60, client=FakeRedis(), fallback=fallback, failure_backoff_seconds=30)
    limiter._client.fail = True
    assert limiter.allow("k") is True
    assert limiter.allow("k") is False
    assert 1 <= limiter.retry_after("k") <= 60
    assert limiter.ping() is False
    # With no fallback the API stays available (fail open).
    fail_open = RedisRateLimiter(1, 60, client=limiter._client, failure_backoff_seconds=30)
    assert fail_open.allow("x") is True
    assert fail_open.allow("x") is True


def test_main_builds_redis_limiters_when_redis_url_is_configured(monkeypatch):
    import app.main as main

    redis = FakeRedis()
    old_client = main._rate_limit_redis_client
    try:
        monkeypatch.setattr(main.settings, "redis_url", "redis://redis:6379/0")
        monkeypatch.setattr(main.settings, "rate_limit_per_minute", 10)
        monkeypatch.setattr(main.settings, "heavy_rate_limit_per_minute", 1)
        monkeypatch.setattr(main, "create_redis_client", lambda url, timeout: redis)
        limiter, heavy = main._build_rate_limiters()
        assert isinstance(limiter, RedisRateLimiter)
        assert all(isinstance(item, RedisRateLimiter) for item in heavy.values())
        assert limiter._client is redis
        assert heavy["backup"]._client is redis
        assert limiter.retry_after("x") >= 1
    finally:
        main._rate_limit_redis_client = old_client
