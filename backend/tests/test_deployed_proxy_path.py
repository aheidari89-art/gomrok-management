"""Test the real deployment path: a live uvicorn server behind proxy headers.

Docker is not available on the build machine, so this test starts the real ASGI
server with the same proxy flags that docker-compose uses and sends real HTTP
requests over a socket. It checks two promises of the deployment:

* Two clients behind nginx keep separate rate-limit buckets.
* A forged left entry in X-Forwarded-For does not give a client a fresh bucket.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from sqlalchemy import create_engine

BACKEND = Path(__file__).resolve().parents[1]

# The running server trusts this address, the way nginx is trusted in Docker.
PROXY_ADDRESS = "127.0.0.1"
# Requests per minute for each client, so a test finishes in a few calls.
LIMIT = 2


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until_ready(url: str, timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"the test server did not answer {url}")


def _get(base: str, forwarded_for: str | None = None) -> tuple[int, str]:
    request = urllib.request.Request(base + "/api/health")
    if forwarded_for is not None:
        request.add_header("X-Forwarded-For", forwarded_for)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers.get("Retry-After", "")
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("Retry-After", "") if error.headers else ""


@pytest.fixture(scope="module")
def live_server():
    from app.db.base import Base
    import app.models  # noqa: F401  # register the tables before create_all

    work_dir = Path(tempfile.mkdtemp(prefix="gomrok_proxy_"))
    database_url = f"sqlite:///{(work_dir / 'proxy.sqlite3').as_posix()}"
    create_engine(database_url).dispose()
    engine = create_engine(database_url)
    Base.metadata.create_all(bind=engine)
    engine.dispose()

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "ENVIRONMENT": "test",
        "RATE_LIMIT_PER_MINUTE": str(LIMIT),
        "HEAVY_RATE_LIMIT_PER_MINUTE": "100000",
        "TRUSTED_PROXIES": PROXY_ADDRESS,
        "JWT_SECRET_KEY": "TEST_ONLY_SECRET_KEY_WITH_MORE_THAN_32_CHARACTERS",
        "UPLOAD_DIR": str(work_dir / "documents"),
        "EXPORT_DIR": str(work_dir / "exports"),
        "SERVICE_LOG_FILE": str(work_dir / "backend.log"),
        "SERVICE_LOG_TO_FILE": "false",
        "CORS_ORIGINS": "https://localhost",
    }
    log_path = work_dir / "uvicorn.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(port),
             "--proxy-headers", f"--forwarded-allow-ips={PROXY_ADDRESS}"],
            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            _wait_until_ready(base + "/ready")
            yield base
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=15)
    if process.returncode not in (0, -15, 1):
        print(log_path.read_text(encoding="utf-8", errors="replace"))


def test_each_forwarded_client_has_its_own_bucket(live_server):
    statuses = [_get(live_server, "203.0.113.10")[0] for _ in range(LIMIT + 1)]
    assert statuses == [200] * LIMIT + [429]

    blocked, retry_after = _get(live_server, "203.0.113.10")
    assert blocked == 429
    assert int(retry_after) >= 1

    # A second client behind the same proxy must not be blocked by the first.
    assert _get(live_server, "203.0.113.11")[0] == 200


def test_forged_left_entry_does_not_create_a_fresh_bucket(live_server):
    # nginx overwrites X-Forwarded-For, so only the right entry is real. A client
    # that adds a fake left entry must still spend its own bucket.
    assert [_get(live_server, "203.0.113.20")[0] for _ in range(LIMIT)] == [200] * LIMIT
    assert _get(live_server, "198.18.0.99, 203.0.113.20")[0] == 429


def test_ready_probe_is_not_limited(live_server):
    for _ in range(LIMIT + 3):
        with urllib.request.urlopen(live_server + "/ready", timeout=10) as response:
            assert response.status == 200
