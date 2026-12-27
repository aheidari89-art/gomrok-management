"""Report optimization: shared summaries, streaming exports and date/row caps."""
import io
import tempfile
from pathlib import Path
from uuid import uuid4

import openpyxl
from sqlalchemy import select

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import ReportSummary
from app.services.cache import report_cache
from conftest import make_case

ANCHOR = {"anchor": "2026-12-25T12:00:00+03:30"}
RANGE_URLS = (
    "/api/reports/cases",
    "/api/reports/expense-summary",
    "/api/reports/owner-profit",
    "/api/reports/bank-accounts",
    "/api/reports/bank-reconciliation",
    "/api/reports/export.xlsx?report_type=expenses",
    "/api/audit-logs/export",
)


def _category(client, headers, name="هزینه سقف گزارش"):
    response = client.post("/api/categories", headers=headers, json={
        "name": name, "expense_type": "VARIABLE", "default_amount_rial": 10000,
        "amount_editable": True, "requires_attachment": False, "is_active": True})
    assert response.status_code == 201, response.text
    return response.json()


def _expense(client, headers, case_id, category_id, amount=10000, occurred_at="2026-12-23T11:00:00+03:30"):
    response = client.post("/api/expenses", headers=headers, json={
        "truck_case_id": case_id, "category_id": category_id, "amount_rial": amount,
        "occurred_at": occurred_at, "client_uuid": str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def test_dashboard_summary_is_persisted_and_reused_across_workers(client, admin_headers, monkeypatch):
    import app.api.router as router_module

    first = client.get("/api/reports/dashboard", headers=admin_headers, params=ANCHOR)
    assert first.status_code == 200, first.text
    with SessionLocal() as db:
        keys = [row.cache_key for row in db.scalars(select(ReportSummary)).all()]
    assert any(key.startswith("dashboard:") for key in keys)

    # Simulate a second worker with an empty process cache: the stored summary is used
    # and the expensive builder is not called again.
    report_cache.clear()
    def should_not_run(*_args, **_kwargs):
        raise AssertionError("stored report summary was not reused")
    monkeypatch.setattr(router_module, "_build_dashboard_report", should_not_run)
    again = client.get("/api/reports/dashboard", headers=admin_headers, params=ANCHOR)
    assert again.status_code == 200, again.text
    assert again.json() == first.json()


def test_write_clears_shared_summary_and_report_is_fresh(client, admin_headers):
    before = client.get("/api/reports/dashboard", headers=admin_headers, params=ANCHOR).json()
    with SessionLocal() as db:
        assert db.scalars(select(ReportSummary)).all()
    make_case(client, admin_headers, tractor_plate="91-111الف91", entry_at="2026-12-23T10:00:00+03:30")
    with SessionLocal() as db:
        assert db.scalars(select(ReportSummary)).all() == []
    after = client.get("/api/reports/dashboard", headers=admin_headers, params=ANCHOR).json()
    assert after["cards"]["case_count"]["value"] == before["cards"]["case_count"]["value"] + 1


def test_report_date_range_cap_and_order_validation(client, admin_headers, monkeypatch):
    make_case(client, admin_headers, entry_at="2026-01-15T10:00:00+03:30")
    monkeypatch.setattr(settings, "report_max_range_days", 30)
    wide = {"from_date": "2026-01-01T00:00:00+03:30", "to_date": "2026-03-01T00:00:00+03:30"}
    for url in RANGE_URLS:
        response = client.get(url, headers=admin_headers, params=wide)
        assert response.status_code == 422, (url, response.status_code, response.text)
        assert "بازه" in response.json()["detail"] or "تاریخ" in response.json()["detail"]
    reversed_range = {"from_date": "2026-02-01T00:00:00+03:30", "to_date": "2026-01-01T00:00:00+03:30"}
    response = client.get("/api/reports/cases", headers=admin_headers, params=reversed_range)
    assert response.status_code == 422 and "تاریخ پایان" in response.json()["detail"]
    # A range within the configured cap still works.
    ok = {"from_date": "2026-01-10T00:00:00+03:30", "to_date": "2026-01-20T00:00:00+03:30"}
    assert client.get("/api/reports/cases", headers=admin_headers, params=ok).status_code == 200


def test_report_record_cap_applies_to_cases_and_exports(client, admin_headers, monkeypatch):
    cases = [make_case(client, admin_headers, tractor_plate=f"92-{index}00ب92",
                       entry_at=f"2026-12-2{index}T10:00:00+03:30") for index in (1, 2, 3)]
    monkeypatch.setattr(settings, "report_max_rows", 2)
    for url in ("/api/reports/cases", "/api/reports/case-profit", "/api/reports/export.xlsx?report_type=cases"):
        response = client.get(url, headers=admin_headers)
        assert response.status_code == 422, (url, response.status_code, response.text)
        assert "سقف مجاز" in response.json()["detail"]
    # Selected case ids are also capped by the visible case count.
    selected = client.get("/api/reports/cases", headers=admin_headers,
                          params={"case_ids": ",".join(case["id"] for case in cases)})
    assert selected.status_code == 422


def test_report_record_cap_applies_to_expenses_and_bank_lines(client, admin_headers, monkeypatch):
    case = make_case(client, admin_headers, entry_at="2026-12-23T10:00:00+03:30")
    category = _category(client, admin_headers)
    for _ in range(3):
        _expense(client, admin_headers, case["id"], category["id"])
    bank = client.post("/api/banks", headers=admin_headers, json={
        "bank_name": "بانک سقف", "account_title": "حساب سقف", "account_number": "123123",
        "opening_balance_rial": 0, "is_active": True})
    assert bank.status_code == 201, bank.text
    for _ in range(3):
        line = client.post("/api/bank-lines", headers=admin_headers, json={
            "bank_account": "حساب سقف", "occurred_at": "2026-12-23T11:00:00+03:30",
            "debit_rial": 5000, "credit_rial": 0})
        assert line.status_code == 201, line.text
    monkeypatch.setattr(settings, "report_max_rows", 2)
    for url in ("/api/reports/expense-summary", "/api/reports/export.xlsx?report_type=expenses",
                "/api/reports/bank-accounts"):
        response = client.get(url, headers=admin_headers)
        assert response.status_code == 422, (url, response.status_code, response.text)
        assert "سقف مجاز" in response.json()["detail"]


def test_large_exports_stream_in_chunks_and_remove_temp_files(client, admin_headers, monkeypatch):
    import app.api.router as router_module

    case = make_case(client, admin_headers, tractor_plate="93-111ج93", entry_at="2026-12-23T10:00:00+03:30")
    temp_dir = Path(tempfile.gettempdir())
    before = set(temp_dir.glob("gomrok-report-*"))
    monkeypatch.setattr(router_module, "STREAM_CHUNK_SIZE", 1024)

    xlsx = client.get("/api/reports/export.xlsx", headers=admin_headers,
                      params={"report_type": "cases", "case_ids": case["id"]})
    assert xlsx.status_code == 200, xlsx.text
    workbook = openpyxl.load_workbook(io.BytesIO(xlsx.content))
    assert workbook.sheetnames == ["Trucks", "Expenses"]
    pdf = client.get("/api/reports/export.pdf", headers=admin_headers, params={"case_ids": case["id"]})
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF-") and pdf.content.rstrip().endswith(b"%%EOF")
    audit_csv = client.get("/api/audit-logs/export", headers=admin_headers, params={"format": "csv"})
    assert audit_csv.status_code == 200, audit_csv.text
    assert audit_csv.content.startswith("\ufeff".encode("utf-8"))
    lines = audit_csv.content.decode("utf-8-sig").splitlines()
    assert "زمان" in lines[0]
    audit_json = client.get("/api/audit-logs/export", headers=admin_headers, params={"format": "json"})
    assert audit_json.status_code == 200, audit_json.text
    after = set(temp_dir.glob("gomrok-report-*"))
    assert after <= before
