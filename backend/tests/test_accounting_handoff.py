"""The accounting hand-off must leave one verified ZIP in the shared inbox.

Checks: the ZIP exists, its sha256 matches the API header, and manifest.json
describes all nine worksheets with their columns.
"""
import hashlib
import json
import zipfile

from app.core.config import settings
from conftest import export_body, make_case

SHEETS = {
    "Trucks": ["case_id", "case_number", "tractor_plate", "driver_name", "driver_mobile", "cargo_owner",
               "entry_date_jalali", "entry_time", "declaration_number", "cargo_description", "status", "cargo_type"],
    "Expenses": ["expense_id", "client_uuid", "case_id", "case_number", "tractor_plate", "expense_category",
                 "expense_type", "amount_rial", "amount_usd", "date_jalali", "time", "description", "created_by",
                 "bank_account", "cargo_owner"],
    "Receipts": ["receipt_id", "case_id", "case_number", "cargo_owner", "amount_rial", "amount_usd", "receipt_type",
                 "bank_account", "date_jalali", "time", "description", "created_by"],
    "Banks": ["account_id", "bank_name", "account_title", "account_number", "sheba", "card_number", "account_type",
              "holder_name", "branch", "opened_date_jalali", "opening_balance_rial", "opening_balance_usd",
              "is_active", "note"],
    "BankLines": ["line_id", "bank_account", "date_jalali", "time", "description", "reference", "debit_rial",
                  "credit_rial", "title", "reason", "created_by"],
    "Owners": ["owner_id", "owner_name", "mobile", "company", "address", "note"],
    "Summary": ["case_id", "case_number", "tractor_plate", "fixed_expenses_total", "variable_expenses_total",
                "total_expenses", "expense_count", "attachment_count", "receipts_total", "net_amount"],
    "Documents": ["attachment_id", "case_id", "expense_id", "original_filename", "export_filename", "content_type",
                  "size_bytes"],
    "Export_Info": ["batch_number", "date_jalali", "time", "created_by", "case_count", "expense_count",
                    "total_amount_rial"],
}


def ready_case(client, headers):
    case = make_case(client, headers)
    for version, target in ((1, "IN_PROGRESS"), (2, "READY_FOR_ACCOUNTING")):
        body = {"version": version, "target": target}
        if target == "READY_FOR_ACCOUNTING":
            body["no_pending_local_operations"] = True
        response = client.post(f"/api/cases/{case['id']}/status", headers=headers, json=body)
        assert response.status_code == 200, response.text
    return case


def test_export_leaves_verified_zip_in_shared_inbox(client, admin_headers, tmp_path, monkeypatch):
    inbox = tmp_path / "accounting_inbox"
    monkeypatch.setattr(settings, "accounting_inbox_dir", str(inbox))
    case = ready_case(client, admin_headers)
    headers = {**admin_headers, "Idempotency-Key": "handoff-test-0001"}
    exported = client.post("/api/accounting/export", headers=headers, json=export_body(client, admin_headers, [case["id"]]))
    assert exported.status_code == 200, exported.text

    batch_number = exported.headers["X-Export-Batch-Number"]
    files = [path for path in inbox.iterdir() if path.is_file()]
    assert [path.name for path in files] == [f"{batch_number}.zip"]
    archive = files[0].read_bytes()
    assert hashlib.sha256(archive).hexdigest() == exported.headers["X-Export-SHA256"]

    with zipfile.ZipFile(files[0]) as zf:
        names = zf.namelist()
        assert any(name.endswith("/Accounting.xlsx") for name in names)
        manifest_name = next(name for name in names if name.endswith("/manifest.json"))
        manifest = json.loads(zf.read(manifest_name))

    assert manifest["schema_version"]
    assert manifest["source"] == "GOMROK SOFT"
    assert manifest["workbook"] == "Accounting.xlsx"
    assert manifest["batch_number"] == batch_number
    assert manifest["worksheets"] == SHEETS
    assert manifest["case_count"] == 1

    # A retry of the same batch restores the file if someone removed it from the inbox.
    files[0].unlink()
    replay = client.post("/api/accounting/export", headers=headers, json=export_body(client, admin_headers, [case["id"]]))
    assert replay.status_code == 200
    assert replay.headers.get("X-Idempotent-Replay") == "true"
    assert (inbox / f"{batch_number}.zip").is_file()
