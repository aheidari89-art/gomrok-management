"""Scale infrastructure tests: shared limiter, export job queue and standard pagination."""
import io
import zipfile
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.session import SessionLocal
from app.models import ApiRateLimit
from app.services.jobs import process_pending_jobs, run_all_pending_jobs
from app.core.rate_limit import DatabaseRateLimiter
from app.core.config import settings
from conftest import make_accountant, make_case


def ready_case(client, headers, plate="90-900ب90", declaration="QUEUE-TEST"):
    case = make_case(client, headers, tractor_plate=plate, declaration_number=declaration)
    for version, target in ((1, "IN_PROGRESS"), (2, "READY_FOR_ACCOUNTING")):
        body = {"version": version, "target": target}
        if target == "READY_FOR_ACCOUNTING":
            body["no_pending_local_operations"] = True
        response = client.post(f"/api/cases/{case['id']}/status", headers=headers, json=body)
        assert response.status_code == 200, response.text
    return case


def test_standard_pagination_envelope_and_legacy_list(client, admin_headers):
    for index in range(5):
        make_case(client, admin_headers, tractor_plate=f"10-10{index}ب10", declaration_number=f"PAGE-{index}")

    page = client.get("/api/cases", params={"page": 2, "page_size": 2}, headers=admin_headers)
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["page"] == 2 and body["page_size"] == 2 and body["total"] == 5
    assert body["pages"] == 3 and body["has_more"] is True and len(body["items"]) == 2
    last = client.get("/api/cases", params={"page": 3, "page_size": 2}, headers=admin_headers).json()
    assert last["has_more"] is False and len(last["items"]) == 1

    legacy = client.get("/api/cases", params={"limit": 2}, headers=admin_headers)
    assert legacy.status_code == 200 and isinstance(legacy.json(), list) and len(legacy.json()) == 2

    audit = client.get("/api/audit-logs", params={"page": 1, "page_size": 2}, headers=admin_headers)
    assert audit.status_code == 200, audit.text
    audit_body = audit.json()
    assert audit_body["total"] >= 5 and audit_body["page"] == 1 and len(audit_body["items"]) == 2
    legacy_audit = client.get("/api/audit-logs", params={"limit": 2}, headers=admin_headers)
    assert isinstance(legacy_audit.json(), list) and len(legacy_audit.json()) == 2


def test_accounting_export_queue_processes_job_and_downloads_zip(client, admin_headers):
    accountant_id, accountant_headers = make_accountant(client, admin_headers, "queue-accountant")
    case = ready_case(client, admin_headers, declaration="QUEUED-1")
    payload = {"case_ids": [case["id"]], "recipient_id": accountant_id, "tags": ["آزمون"]}
    key = "queue-test-key-0001"

    created = client.post("/api/accounting/export/jobs", headers={**admin_headers, "Idempotency-Key": key}, json=payload)
    assert created.status_code == 202, created.text
    job = created.json()
    assert job["status"] == "PENDING" and job["download_url"] is None

    replay = client.post("/api/accounting/export/jobs", headers={**admin_headers, "Idempotency-Key": key}, json=payload)
    assert replay.status_code == 202 and replay.json()["id"] == job["id"]
    conflict = client.post("/api/accounting/export/jobs", headers={**admin_headers, "Idempotency-Key": key},
                           json={**payload, "tags": ["دیگر"]})
    assert conflict.status_code == 409

    processed = process_pending_jobs(SessionLocal)
    assert processed == 1
    done = client.get(f"/api/accounting/export/jobs/{job['id']}", headers=admin_headers).json()
    assert done["status"] == "DONE" and done["batch_id"] and done["download_url"]
    assert done["batch_number"].startswith("EX-")

    download = client.get(done["download_url"], headers=admin_headers)
    assert download.status_code == 200 and download.content[:2] == b"PK"
    assert download.headers.get("x-export-batch-id") == done["batch_id"]
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert any(name.endswith("Accounting.xlsx") for name in archive.namelist())

    # The recipient accountant can download the finished job's batch; another accountant cannot.
    recipient_download = client.get(done["download_url"], headers=accountant_headers)
    assert recipient_download.status_code == 200
    _, other_headers = make_accountant(client, admin_headers, "queue-other")
    assert client.get(done["download_url"], headers=other_headers).status_code == 404
    assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).json()["status"] == "EXPORTED"

    jobs = client.get("/api/accounting/export/jobs", params={"page": 1, "page_size": 5}, headers=admin_headers).json()
    assert jobs["total"] == 1 and jobs["items"][0]["id"] == job["id"]
    batches = client.get("/api/accounting/batches", params={"page": 1, "page_size": 1}, headers=admin_headers).json()
    assert batches["total"] == 1 and batches["items"][0]["batch_number"] == done["batch_number"]


def test_tenant_export_job_runs_in_its_own_database_and_folder(client, admin_headers):
    slug = f"org-{uuid4().hex[:8]}"
    username = f"admin-{slug}"
    created = client.post("/api/systems", headers=admin_headers, json={
        "name": "سازمان صف", "slug": slug, "admin_full_name": "مدیر سازمان",
        "admin_username": username, "admin_password": "System-Admin-123!"})
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={"username": username, "password": "System-Admin-123!", "system": slug})
    assert login.status_code == 200, login.text
    tenant_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    accountant = client.post("/api/users", headers=tenant_headers, json={
        "username": f"acc-{slug}", "password": "Tenant-Acc-123!", "full_name": "حسابدار سازمان",
        "role": "ACCOUNTING"})
    assert accountant.status_code == 201, accountant.text
    case = ready_case(client, tenant_headers, plate="71-717ب71", declaration="TENANT-QUEUE")
    queued = client.post("/api/accounting/export/jobs", headers=tenant_headers, json={
        "case_ids": [case["id"]], "recipient_id": accountant.json()["id"]})
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["id"]

    processed = run_all_pending_jobs(SessionLocal)
    assert processed == 1
    done = client.get(f"/api/accounting/export/jobs/{job_id}", headers=tenant_headers).json()
    assert done["status"] == "DONE" and done["download_url"]
    download = client.get(done["download_url"], headers=tenant_headers)
    assert download.status_code == 200 and download.content[:2] == b"PK"
    tenant_exports = Path(settings.systems_dir) / slug / "exports"
    assert (tenant_exports / f"{done['batch_number']}.zip").is_file()
    assert client.get("/api/accounting/export/jobs", headers=admin_headers).json()["total"] == 0
    assert client.get("/api/accounting/batches", headers=admin_headers).json() == []


def test_database_rate_limiter_is_shared_between_workers(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'rate-limit.sqlite').as_posix()}",
                           connect_args={"check_same_thread": False})
    ApiRateLimit.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    try:
        now = [120.0]
        first = DatabaseRateLimiter(2, 60, clock=lambda: now[0], session_factory=factory, bucket="api")
        second = DatabaseRateLimiter(2, 60, clock=lambda: now[0], session_factory=factory, bucket="api")
        assert first.allow("203.0.113.5") and second.allow("203.0.113.5")
        assert not first.allow("203.0.113.5") and not second.allow("203.0.113.5")
        assert second.allow("203.0.113.6")
        assert 1 <= first.retry_after("203.0.113.5") <= 60
        now[0] = 180.0
        assert first.allow("203.0.113.5")
    finally:
        engine.dispose()
