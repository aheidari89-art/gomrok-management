"""Regression tests for the v0.3.7 review findings."""
import io
from pathlib import Path
from uuid import uuid4

from test_system import create_category


def test_case_patch_null_required_fields_is_422(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    for field in ("tractor_plate", "entry_at"):
        r = client.patch(f"/api/cases/{case['id']}", headers=admin_headers, json={field: None, "version": case["version"]})
        assert r.status_code == 422, (field, r.status_code, r.text)


def test_overlong_values_are_422_not_500(client, admin_headers):
    r = client.post("/api/drivers", headers=admin_headers, json={"full_name": "راننده", "mobile": "9" * 31})
    assert r.status_code == 422
    r = client.post("/api/owners", headers=admin_headers, json={"name": "صاحب بار", "economic_code": "1" * 31})
    assert r.status_code == 422
    r = client.post("/api/cases", headers=admin_headers, json={"id": "x" * 37, "tractor_plate": "12-345", "entry_at": "2026-11-08T10:00:00+03:30"})
    assert r.status_code == 422


def test_one_receipt_can_back_two_expenses_and_case_becomes_ready(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name="رسید مشترک", requires_attachment=True, expense_type="VARIABLE", default_amount_rial=None)
    expenses = [client.post("/api/expenses", headers=admin_headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "category_id": category["id"],
        "amount_rial": 1000 + i, "occurred_at": "2026-11-08T11:00:00+03:30"}).json() for i in range(2)]
    png = b"\x89PNG\r\n\x1a\n" + b"shared-receipt"
    for exp in expenses:
        r = client.post(f"/api/cases/{case['id']}/attachments", headers=admin_headers, data={"expense_id": exp["id"]},
                        files={"file": ("receipt.png", io.BytesIO(png), "image/png")})
        assert r.status_code == 201, r.text
    current = client.get(f"/api/cases/{case['id']}", headers=admin_headers).json()
    r = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json={"version": current["version"], "target": "IN_PROGRESS"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                    json={"version": r.json()["version"], "target": "READY_FOR_ACCOUNTING", "no_pending_local_operations": True})
    assert r.status_code == 200, r.text


def test_device_id_is_written_to_audit_log(client, admin_headers):
    headers = {**admin_headers, "X-Device-ID": "desktop-test-device-1"}
    driver = client.post("/api/drivers", headers=headers, json={"full_name": "راننده دستگاه"}).json()
    logs = client.get(f"/api/audit-logs?entity_id={driver['id']}", headers=admin_headers).json()
    assert logs and logs[0]["device_id"] == "desktop-test-device-1"


def test_tests_do_not_write_exports_into_the_project():
    from app.core.config import settings
    project_exports = (Path(__file__).resolve().parents[1] / "var" / "exports").resolve()
    assert Path(settings.export_dir).resolve() != project_exports


def test_cors_exposes_export_headers(client):
    r = client.options("/api/health", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    r = client.get("/api/health", headers={"Origin": "http://localhost:5173"})
    exposed = r.headers.get("access-control-expose-headers", "")
    assert "Content-Disposition" in exposed and "X-Export-Batch-Id" in exposed


def test_excel_amounts_use_thousands_separator(client, admin_headers):
    import openpyxl
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name="مبلغ اکسل", expense_type="VARIABLE", default_amount_rial=None)
    client.post("/api/expenses", headers=admin_headers, json={"client_uuid": str(uuid4()), "truck_case_id": case["id"],
                "category_id": category["id"], "amount_rial": 1500000, "occurred_at": "2026-11-08T11:00:00+03:30"})
    r = client.get("/api/reports/export.xlsx?report_type=expenses", headers=admin_headers)
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    col = [c.value for c in ws[1]].index("amount_rial") + 1
    cell = ws.cell(row=2, column=col)
    assert cell.value == 1500000 and cell.number_format == "#,##0"
