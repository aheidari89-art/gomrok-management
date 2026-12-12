from app.core.rate_limit import SlidingWindowLimiter, heavy_route_bucket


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
