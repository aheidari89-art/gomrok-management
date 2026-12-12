"""The Docker deployment must pass each real client address to the API.

If nginx appended to X-Forwarded-For, or the API trusted that list from anyone,
every user would share one rate-limit bucket or could spoof a fresh one.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "deployment" / "nginx" / "default.conf"
COMPOSE = ROOT / "deployment" / "docker-compose.yml"


def test_nginx_overwrites_forwarded_for_with_the_real_client():
    text = NGINX.read_text(encoding="utf-8")
    block = text[text.index("location /api/"):]
    block = block[:block.index("}")]
    assert "proxy_set_header X-Real-IP $remote_addr;" in block
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in block
    assert "$proxy_add_x_forwarded_for" not in text


def test_compose_trusts_only_the_internal_network():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "TRUSTED_PROXIES:" in text
    assert "172.16.0.0/12" in text
