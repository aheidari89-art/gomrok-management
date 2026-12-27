"""Report SQL aggregation and streaming (write-only) Excel exports."""
import io
from uuid import uuid4

import openpyxl
from conftest import make_case


def _category(client, headers, name, expense_type="VARIABLE"):
    response = client.post("/api/categories", headers=headers, json={
        "name": name, "expense_type": expense_type, "default_amount_rial": 10000,
        "amount_editable": True, "requires_attachment": False, "is_active": True})
    assert response.status_code == 201, response.text
    return response.json()


def _owner(client, headers, name):
    response = client.post("/api/owners", headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _expense(client, headers, case_id, category_id, amount, occurred_at="2026-12-23T11:00:00+03:30"):
    response = client.post("/api/expenses", headers=headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case_id, "category_id": category_id,
        "amount_rial": amount, "occurred_at": occurred_at})
    assert response.status_code == 201, response.text
    return response.json()


def _receipt(client, headers, case_id, amount, occurred_at="2026-12-23T12:00:00+03:30"):
    response = client.post("/api/receipts", headers=headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case_id, "amount_rial": amount,
        "receipt_type": "CASH", "occurred_at": occurred_at})
    assert response.status_code == 201, response.text
    return response.json()


def test_expense_summary_and_owner_profit_group_in_sql(client, admin_headers):
    owner_a = _owner(client, admin_headers, "صاحب بار الف")
    owner_b = _owner(client, admin_headers, "صاحب بار ب")
    category_1 = _category(client, admin_headers, "هزینه الف", "VARIABLE")
    category_2 = _category(client, admin_headers, "هزینه ب", "FIXED")
    case_1 = make_case(client, admin_headers, tractor_plate="51-111ب51",
                       entry_at="2026-12-23T09:00:00+03:30", cargo_owner_id=owner_a["id"])
    case_2 = make_case(client, admin_headers, tractor_plate="52-222ب52",
                       entry_at="2026-12-23T10:00:00+03:30", cargo_owner_id=owner_a["id"])
    case_3 = make_case(client, admin_headers, tractor_plate="53-333ب53",
                       entry_at="2026-12-23T11:00:00+03:30", cargo_owner_id=owner_b["id"])
    _expense(client, admin_headers, case_1["id"], category_1["id"], 100000)
    _expense(client, admin_headers, case_2["id"], category_1["id"], 50000)
    _expense(client, admin_headers, case_3["id"], category_2["id"], 80000)
    _receipt(client, admin_headers, case_1["id"], 200000)
    _receipt(client, admin_headers, case_2["id"], 30000)

    by_category = client.get("/api/reports/expense-summary", headers=admin_headers,
                             params={"group_by": "category"}).json()
    assert by_category == [{"group": "هزینه الف", "amount_rial": 150000},
                           {"group": "هزینه ب", "amount_rial": 80000}]
    by_type = client.get("/api/reports/expense-summary", headers=admin_headers,
                         params={"group_by": "type"}).json()
    assert by_type == [{"group": "FIXED", "amount_rial": 80000},
                       {"group": "VARIABLE", "amount_rial": 150000}]
    by_owner = client.get("/api/reports/expense-summary", headers=admin_headers,
                          params={"group_by": "owner"}).json()
    assert by_owner == [{"group": "صاحب بار الف", "amount_rial": 150000},
                        {"group": "صاحب بار ب", "amount_rial": 80000}]
    by_user = client.get("/api/reports/expense-summary", headers=admin_headers,
                         params={"group_by": "user"}).json()
    assert len(by_user) == 1 and by_user[0]["amount_rial"] == 230000 and by_user[0]["group"]

    profit = client.get("/api/reports/owner-profit", headers=admin_headers).json()
    assert [(row["owner"], row["case_count"], row["expenses_rial"], row["receipts_rial"], row["profit_rial"])
            for row in profit] == [
        ("صاحب بار الف", 2, 150000, 230000, 80000),
        ("صاحب بار ب", 1, 80000, 0, -80000),
    ]


def test_report_excel_exports_use_streaming_workbooks_and_labels(client, admin_headers, monkeypatch):
    import app.api.router as router_module

    owner = _owner(client, admin_headers, "صاحب بار خروجی")
    category = _category(client, admin_headers, "هزینه خروجی")
    case = make_case(client, admin_headers, tractor_plate="54-444ب54",
                     entry_at="2026-12-23T09:00:00+03:30", cargo_owner_id=owner["id"])
    _expense(client, admin_headers, case["id"], category["id"], 150000)
    _receipt(client, admin_headers, case["id"], 50000)
    bank = client.post("/api/banks", headers=admin_headers, json={
        "bank_name": "بانک خروجی", "account_title": "حساب خروجی", "account_number": "555666",
        "opening_balance_rial": 100000, "is_active": True})
    assert bank.status_code == 201, bank.text
    line = client.post("/api/bank-lines", headers=admin_headers, json={
        "bank_account": "حساب خروجی", "occurred_at": "2026-12-23T10:00:00+03:30",
        "debit_rial": 150000, "credit_rial": 0, "title": "پرداخت هزینه", "description": "خط خروجی"})
    assert line.status_code == 201, line.text
    saved = client.put("/api/system/labels", headers=admin_headers,
                       json={"labels": {"expense": "مخارج"}})
    assert saved.status_code == 200, saved.text

    # A streaming workbook localizes each cell while writing; it must not post-process a built workbook.
    def should_not_run(*_args, **_kwargs):
        raise AssertionError("streaming Excel export built and rewrote a full in-memory workbook")
    monkeypatch.setattr(router_module, "_localize_workbook", should_not_run)

    urls = (
        "/api/reports/export.xlsx?report_type=cases",
        "/api/reports/export.xlsx?report_type=expenses",
        "/api/reports/bank-accounts/export.xlsx",
        "/api/reports/bank-reconciliation/export.xlsx",
        "/api/reports/data-health/export.xlsx",
        "/api/reports/receivables-aging/export.xlsx",
        "/api/reports/case-profit/export.xlsx",
        "/api/reports/case-breakdown/export.xlsx",
    )
    for url in urls:
        response = client.get(url, headers=admin_headers)
        assert response.status_code == 200, (url, response.text)
        assert response.content[:2] == b"PK", url
        openpyxl.load_workbook(io.BytesIO(response.content))

    bank_book = openpyxl.load_workbook(io.BytesIO(
        client.get("/api/reports/bank-accounts/export.xlsx", headers=admin_headers).content))
    line_headers = [cell.value for cell in bank_book["BankLines"][1]]
    line_row = dict(zip(line_headers, list(bank_book["BankLines"].iter_rows(min_row=2, values_only=True))[0]))
    assert line_row["title"] == "پرداخت مخارج"

    expense_book = openpyxl.load_workbook(io.BytesIO(
        client.get("/api/reports/export.xlsx?report_type=expenses", headers=admin_headers).content))
    headers = [cell.value for cell in expense_book["Expenses"][1]]
    cell = expense_book["Expenses"].cell(row=2, column=headers.index("amount_rial") + 1)
    assert cell.value == 150000 and cell.number_format == "#,##0"
