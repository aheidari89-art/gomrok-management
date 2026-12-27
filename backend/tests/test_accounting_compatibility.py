"""Compare the GOMROK accounting workbook with the hesab gomrok schema.

The reference schema is read from the sibling project. If that project is not
next to this repository, set HESAB_GOMROK_SCHEMA to its data/schema.py path.
Sample files are written to the system temp folder so they can be opened by hand.
"""
import json
import os
import re
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook

NUMERIC_COLUMNS = {
    "amount_rial", "amount_usd", "opening_balance_rial", "opening_balance_usd",
    "debit_rial", "credit_rial", "size_bytes", "fixed_expenses_total",
    "variable_expenses_total", "total_expenses", "expense_count", "attachment_count",
    "receipts_total", "net_amount", "case_count", "total_amount_rial",
}
# Counts are written as integers; money columns must be numbers too.
DATE_COLUMNS = {"entry_date_jalali", "date_jalali", "opened_date_jalali"}
TIME_COLUMNS = {"entry_time", "time"}
DATE_PATTERN = re.compile(r"^\d{4}/\d{2}/\d{2}$")
TIME_PATTERN = re.compile(r"^\d{2}:\d{2}$")

SAMPLES = Path(tempfile.gettempdir()) / "gomrok_compat_samples"


def reference_schema():
    root = Path(__file__).resolve().parents[4]
    path = Path(os.environ.get("HESAB_GOMROK_SCHEMA", root / "hesab gomrok" / "hesabdari-app" / "data" / "schema.py"))
    if not path.is_file():
        pytest.skip(f"hesab gomrok schema not found: {path}")
    namespace: dict = {}
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)
    return namespace["SCHEMA"]


def build_sample(client, admin_headers):
    """Create one row for every sheet, export it, and return the workbook and manifest."""
    h = admin_headers
    owner = client.post("/api/owners", headers=h, json={"name": "مالک آزمون", "mobile": "09120000000", "notes": "یادداشت"}).json()
    driver = client.post("/api/drivers", headers=h, json={"full_name": "راننده آزمون", "mobile": "09121111111"}).json()
    case = client.post("/api/cases", headers=h, json={
        "tractor_plate": "42-649س65", "entry_at": "2026-11-08T10:00:00+03:30",
        "driver_id": driver["id"], "cargo_owner_id": owner["id"],
        "declaration_number": "DEC-1", "cargo_type": "مواد غذایی", "cargo_description": "بار آزمون",
    }).json()
    category = client.post("/api/categories", headers=h, json={"name": "هزینه آزمون", "expense_type": "VARIABLE"}).json()
    assert client.post("/api/expenses", headers=h, json={
        "client_uuid": "11111111-1111-1111-1111-111111111111", "truck_case_id": case["id"],
        "category_id": category["id"], "amount_rial": 1050000, "exchange_rate": 100000,
        "bank_account": "حساب اصلی", "occurred_at": "2026-11-08T11:00:00+03:30", "description": "هزینه آزمون",
    }).status_code == 201
    assert client.post("/api/banks", headers=h, json={
        "bank_name": "ملت", "account_title": "حساب اصلی", "account_number": "1234567890",
        "sheba": "IR000000000000000000000000", "card_number": "6104330000000000",
        "account_type": "جاری", "holder_name": "شرکت آزمون", "branch": "مرکزی",
        "opened_date_jalali": "1404/01/15", "opening_balance_rial": 5000000,
        "opening_balance_usd": 100.5, "is_active": True, "note": "حساب آزمون",
    }).status_code == 201
    assert client.post("/api/bank-lines", headers=h, json={
        "bank_account": "حساب اصلی", "occurred_at": "2026-11-08T09:00:00+03:30",
        "description": "واریز مشتری", "reference": "REF-1", "credit_rial": 200000, "title": "واریز",
    }).status_code == 201
    assert client.post("/api/receipts", headers=h, json={
        "client_uuid": "33333333-3333-3333-3333-333333333333", "truck_case_id": case["id"],
        "amount_rial": 700000, "exchange_rate": 100000, "receipt_type": "cash",
        "bank_account": "حساب اصلی", "occurred_at": "2026-11-08T12:00:00+03:30", "description": "واریز آزمون",
    }).status_code == 201
    from conftest import make_pdf
    upload = client.post(f"/api/cases/{case['id']}/attachments", headers=h,
                         files={"file": ("sample.pdf", make_pdf('sample'), "application/pdf")})
    assert upload.status_code == 201, upload.text
    for version, target in ((1, "IN_PROGRESS"), (2, "READY_FOR_ACCOUNTING")):
        body = {"version": version, "target": target}
        if target == "READY_FOR_ACCOUNTING":
            body["no_pending_local_operations"] = True
        assert client.post(f"/api/cases/{case['id']}/status", headers=h, json=body).status_code == 200
    from conftest import export_body
    exported = client.post("/api/accounting/export", headers=h, json=export_body(client, h, [case["id"]]))
    assert exported.status_code == 200, exported.text

    SAMPLES.mkdir(parents=True, exist_ok=True)
    for old in SAMPLES.glob("*.xlsx"):
        old.unlink()
    with zipfile.ZipFile(BytesIO(exported.content)) as zf:
        xlsx_name = next(n for n in zf.namelist() if n.endswith("/Accounting.xlsx"))
        manifest_name = next(n for n in zf.namelist() if n.endswith("/manifest.json"))
        xlsx_bytes = zf.read(xlsx_name)
        manifest = json.loads(zf.read(manifest_name))
    workbook_path = SAMPLES / "Accounting.xlsx"
    workbook_path.write_bytes(xlsx_bytes)
    (SAMPLES / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_workbook(workbook_path), manifest, workbook_path


def find_gaps(workbook, schema):
    gaps = []
    expected_sheets = list(schema)
    actual_sheets = list(workbook.sheetnames)
    for name in expected_sheets:
        if name not in actual_sheets:
            gaps.append({"sheet": name, "problem": "برگه نیست"})
    for name in actual_sheets:
        if name not in expected_sheets:
            gaps.append({"sheet": name, "problem": "برگهٔ اضافه"})
    shared = [name for name in actual_sheets if name in expected_sheets]
    if shared != [name for name in expected_sheets if name in actual_sheets]:
        gaps.append({"sheet": "—", "problem": "ترتیب برگه‌ها متفاوت است", "actual": shared})

    for name, expected_columns in schema.items():
        if name not in actual_sheets:
            continue
        sheet = workbook[name]
        header = [cell.value for cell in sheet[1]]
        header = [str(value) for value in header if value is not None]
        for index, column in enumerate(expected_columns):
            if column not in header:
                gaps.append({"sheet": name, "column": column, "problem": "ستون نیست"})
                continue
            actual_index = header.index(column)
            if actual_index != index:
                gaps.append({"sheet": name, "column": column, "problem": "جای ستون متفاوت است",
                             "expected_index": index, "actual_index": actual_index})
        for column in header:
            if column not in expected_columns:
                gaps.append({"sheet": name, "column": column, "problem": "ستون اضافه"})

        for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            for column, value in zip(header, row):
                if value is None:
                    continue
                if column in NUMERIC_COLUMNS and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    gaps.append({"sheet": name, "row": row_number, "column": column,
                                 "problem": "مقدار عددی نیست", "value": repr(value)})
                elif column in DATE_COLUMNS and not (isinstance(value, str) and DATE_PATTERN.match(value)):
                    gaps.append({"sheet": name, "row": row_number, "column": column,
                                 "problem": "قالب تاریخ نیست (YYYY/MM/DD)", "value": repr(value)})
                elif column in TIME_COLUMNS and not (isinstance(value, str) and TIME_PATTERN.match(value)):
                    gaps.append({"sheet": name, "row": row_number, "column": column,
                                 "problem": "قالب ساعت نیست (HH:MM)", "value": repr(value)})
    return gaps


def test_export_matches_hesab_gomrok_schema(client, admin_headers):
    schema = reference_schema()
    workbook, manifest, workbook_path = build_sample(client, admin_headers)
    gaps = find_gaps(workbook, schema)
    report = {"workbook": str(workbook_path), "schema_version": manifest.get("schema_version"),
              "gaps": gaps}
    report_path = SAMPLES / "compatibility_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nsamples: {workbook_path}")
    print(f"report: {report_path}")
    print("gaps:", json.dumps(gaps, ensure_ascii=False))
    assert gaps == [], f"{len(gaps)} gap(s) found; see {report_path}"
