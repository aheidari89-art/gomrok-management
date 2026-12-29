"""Load-test tooling, slow-request ranking and server capacity settings."""
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.base import Base
from app.models import ErrorEvent, ErrorGroup, TruckCase, User
from app.services.errors import record_error
from conftest import make_accountant, make_case

ROOT = Path(__file__).resolve().parents[2]


def test_slowest_requests_are_ranked_and_filtered(client, admin_headers):
    for duration, method, path in ((4100, "GET", "/api/cases"), (900, "GET", "/api/health"),
                                   (2300, "GET", "/api/cases"), (500, "POST", "/api/expenses")):
        record_error("slow", "درخواست کند", detail=f"{method} {path} in {duration} ms (status 200)",
                     path=path, method=method, status_code=200, duration_ms=duration,
                     user="testadmin", context={"query": "token=secret"})
    record_error("server", "خطای سرور", path="/api/cases", method="GET", status_code=500)

    response = client.get("/api/admin/errors/slowest", headers=admin_headers,
                          params={"limit": 2, "hours": 24, "min_duration_ms": 0})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["threshold_ms"] == settings.slow_request_ms
    assert [item["duration_ms"] for item in data["items"]] == [4100, 2300]
    assert all(item["source"] == "slow" for item in data["items"])
    assert data["items"][0]["path"] == "/api/cases" and data["items"][0]["method"] == "GET"
    assert data["by_path"][0]["path"] == "/api/cases"
    assert data["by_path"][0]["count"] == 2 and data["by_path"][0]["max_duration_ms"] == 4100
    assert data["total_slow"] == 4

    filtered = client.get("/api/admin/errors/slowest", headers=admin_headers,
                          params={"limit": 10, "hours": 24, "min_duration_ms": 3000}).json()
    assert [item["duration_ms"] for item in filtered["items"]] == [4100]
    assert filtered["total_slow"] == 1


def test_slowest_requests_requires_admin(client, admin_headers):
    _, accountant = make_accountant(client, admin_headers)
    assert client.get("/api/admin/errors/slowest", headers=accountant).status_code == 403
    assert client.get("/api/admin/errors/slowest").status_code in (401, 403)


def test_slow_request_monitor_records_route_template_and_response_time(client, admin_headers, monkeypatch):
    case = make_case(client, admin_headers, entry_at="2026-12-23T10:00:00+03:30")
    monkeypatch.setattr(settings, "slow_request_ms", 0.000001)
    response = client.get(f"/api/cases/{case['id']}", headers=admin_headers)
    assert response.status_code == 200
    header = response.headers.get("x-response-time-ms")
    assert header is not None and int(header) >= 0
    monitor = client.get("/api/admin/errors/slowest", headers=admin_headers,
                         params={"limit": 20, "hours": 1, "min_duration_ms": 0})
    assert monitor.status_code == 200, monitor.text
    matching = [item for item in monitor.json()["items"]
                if item["path"] == "/api/cases/{case_id}" and item["method"] == "GET"
                and item["status_code"] == 200]
    assert matching, monitor.json()["items"]
    assert matching[0]["duration_ms"] >= 0


def test_slow_request_monitor_reuses_request_session(client, admin_headers, monkeypatch):
    import app.services.errors as errors
    from app.core.config import settings

    class FailingFactory:
        def __call__(self):
            raise AssertionError("slow-request monitor opened a second pooled connection")

    monkeypatch.setattr(settings, "slow_request_ms", 0.000001)
    monkeypatch.setattr(errors, "SessionLocal", FailingFactory())
    response = client.get("/api/cases?page=1&page_size=5", headers=admin_headers)
    assert response.status_code == 200
    # The slowest endpoint itself also uses the request session; the /api/cases event must exist.
    observed = client.get("/api/admin/errors/slowest", headers=admin_headers,
                          params={"limit": 20, "hours": 1, "min_duration_ms": 0})
    assert observed.status_code == 200, observed.text
    assert any(item["path"] == "/api/cases" for item in observed.json()["items"]), observed.json()["items"]


def test_record_error_stores_in_database_without_legacy_file(client, monkeypatch):
    import app.services.errors as errors
    from app.db.session import SessionLocal

    marker = f"db-only-{uuid4().hex}"

    def fail_legacy(*_args, **_kwargs):
        raise AssertionError("legacy errors.jsonl must not be used when the database works")

    monkeypatch.setattr(errors, "_append_legacy_file", fail_legacy)
    record_error("app", marker, path="/api/cases", method="GET")
    with SessionLocal() as db:
        group = db.scalar(select(ErrorGroup).where(ErrorGroup.message == marker))
        assert group is not None and group.occurrence_count == 1
        assert db.scalar(select(func.count()).select_from(ErrorEvent)
                         .where(ErrorEvent.group_id == group.id)) == 1


def test_client_error_endpoint_reuses_request_session(client, admin_headers, monkeypatch):
    import app.services.errors as errors

    class FailingFactory:
        def __call__(self):
            raise AssertionError("client error endpoint opened a second pooled connection")

    monkeypatch.setattr(errors, "SessionLocal", FailingFactory())
    marker = f"client-error-{uuid4().hex}"
    response = client.post("/api/errors/client", headers=admin_headers, json={"message": marker})
    assert response.status_code == 200, response.text
    rows = client.get("/api/admin/errors", headers=admin_headers, params={"q": marker}).json()
    assert any(row["message"] == marker for row in rows)


def test_record_error_concurrent_writes_keep_count_and_events(client, monkeypatch):
    import app.services.errors as errors
    from app.db.session import SessionLocal

    def fail_legacy(*_args, **_kwargs):
        raise AssertionError("legacy errors.jsonl must not be used")

    monkeypatch.setattr(errors, "_append_legacy_file", fail_legacy)
    marker = f"concurrent-{uuid4().hex}"
    with ThreadPoolExecutor(max_workers=8) as pool:
        refs = list(pool.map(lambda index: record_error("app", marker, detail=str(index),
                                                         path="/api/cases", method="GET"), range(40)))
    assert len(set(refs)) == 40
    with SessionLocal() as db:
        groups = db.scalars(select(ErrorGroup).where(ErrorGroup.message == marker)).all()
        assert len(groups) == 1
        group = groups[0]
        assert group.occurrence_count == 40
        assert db.scalar(select(func.count()).select_from(ErrorEvent)
                         .where(ErrorEvent.group_id == group.id)) == 40


def test_legacy_error_file_fallback_is_append_only_and_reads_tail(client, monkeypatch, tmp_path):
    import app.services.errors as errors

    class FailingFactory:
        def __call__(self):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    monkeypatch.setattr(errors, "SessionLocal", FailingFactory())
    first = record_error("app", "fallback-one")
    second = record_error("app", "fallback-two")
    legacy = tmp_path / "errors.jsonl"
    lines = legacy.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert first in lines[0] and second in lines[1] and "fallback-one" in lines[0]
    latest = errors.recent_errors(1)
    assert len(latest) == 1 and latest[0]["message"] == "fallback-two"


def test_load_test_seed_builds_100k_ready_rows_in_batches(tmp_path):
    spec = importlib.util.spec_from_file_location("gomrok_load_test", ROOT / "scripts" / "load_test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.DEFAULT_CASES == 100_000
    assert module.DEFAULT_USERS >= 30
    url = f"sqlite:///{(tmp_path / 'load.sqlite').as_posix()}"
    engine = create_engine(url)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            db.add(User(id="load-admin-id", username="admin", password_hash="x", full_name="Load Admin",
                        role="ADMIN"))
            db.commit()
        result = module.seed_cases(url, username="admin", count=23, batch_size=7)
        assert result["created"] == 23 and result["total_load_cases"] == 23
        with Session(engine) as db:
            count = db.scalar(select(func.count()).select_from(TruckCase)
                              .where(TruckCase.case_number.like("LOAD-%")))
            assert count == 23
            numbers = db.scalars(select(TruckCase.case_number).order_by(TruckCase.case_number)).all()
            assert numbers[0] == "LOAD-000001" and numbers[-1] == "LOAD-000023"
            first = db.scalar(select(TruckCase).where(TruckCase.case_number == "LOAD-000001"))
            assert first.created_by == "load-admin-id"
        again = module.seed_cases(url, username="admin", count=23, batch_size=7)
        assert again["created"] == 0 and again["total_load_cases"] == 23
    finally:
        engine.dispose()
    assert module.percentile([10.0, 20.0, 30.0, 40.0], 0.5) == 25.0
    requests = module.build_scenario_requests(60, ["case-1"], seed=7)
    assert len(requests) == 60 and all(path.startswith("/api/") for _name, _method, path in requests)


def test_server_capacity_settings_are_present():
    compose = (ROOT / "deployment" / "docker-compose.yml").read_text(encoding="utf-8")
    nginx = (ROOT / "deployment" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    dockerfile = (ROOT / "deployment" / "Dockerfile.frontend").read_text(encoding="utf-8")
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    script = (ROOT / "scripts" / "load_test.py").read_text(encoding="utf-8")
    guide = (ROOT / "docs" / "load_testing.md").read_text(encoding="utf-8")
    assert "POSTGRES_MAX_CONNECTIONS:-300" in compose
    assert "UVICORN_LIMIT_CONCURRENCY:-256" in compose
    assert "SLOW_REQUEST_MS: ${SLOW_REQUEST_MS:-1500}" in compose
    assert "DB_POOL_TIMEOUT" in compose and "DB_POOL_RECYCLE" in compose
    assert "worker_connections 4096;" in nginx and "worker_processes auto;" in nginx
    assert "deployment/nginx/nginx.conf /etc/nginx/nginx.conf" in dockerfile
    assert "POSTGRES_MAX_CONNECTIONS=300" in env_example
    assert "POSTGRES_MAX_CONNECTIONS" in guide and "100000" in guide
    assert "100_000" in script and "ThreadPoolExecutor" in script
    assert "/api/admin/errors/slowest" in script
