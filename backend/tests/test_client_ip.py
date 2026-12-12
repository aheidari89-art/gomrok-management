from starlette.requests import Request

from app.core.client_ip import client_ip


def make_request(peer: str, headers: dict[str, str] | None = None) -> Request:
    raw = [(name.lower().encode(), value.encode()) for name, value in (headers or {}).items()]
    return Request({
        "type": "http", "method": "GET", "path": "/api/health", "scheme": "http",
        "query_string": b"", "server": ("api", 8000), "client": (peer, 40000), "headers": raw,
    })


def test_untrusted_peer_ignores_forwarded_headers():
    request = make_request("198.51.100.20", {"x-forwarded-for": "203.0.113.5",
                                             "x-real-ip": "203.0.113.5"})
    assert client_ip(request, trusted_proxies="172.16.0.0/12") == "198.51.100.20"


def test_trusted_proxy_uses_the_forwarded_client():
    request = make_request("172.18.0.2", {"x-forwarded-for": "203.0.113.5"})
    assert client_ip(request, trusted_proxies="172.16.0.0/12") == "203.0.113.5"


def test_forged_left_entry_does_not_win():
    # The trusted proxy appends the peer it saw. A client cannot invent the left entry.
    request = make_request("172.18.0.2", {"x-forwarded-for": "10.9.9.9, 203.0.113.5"})
    assert client_ip(request, trusted_proxies="172.16.0.0/12") == "203.0.113.5"


def test_all_proxies_fall_back_to_real_ip_then_peer():
    forwarded = make_request("172.18.0.2", {"x-forwarded-for": "172.18.0.3",
                                            "x-real-ip": "203.0.113.9"})
    assert client_ip(forwarded, trusted_proxies="172.16.0.0/12") == "203.0.113.9"
    peer_only = make_request("172.18.0.2")
    assert client_ip(peer_only, trusted_proxies="172.16.0.0/12") == "172.18.0.2"


def test_malformed_forwarded_value_is_skipped():
    request = make_request("172.18.0.2", {"x-forwarded-for": "not-an-ip, 203.0.113.7"})
    assert client_ip(request, trusted_proxies="172.16.0.0/12") == "203.0.113.7"
