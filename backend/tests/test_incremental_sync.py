"""Incremental /api/sync/bootstrap: since cursor, deletion ids, ETag/304 and gzip."""
import time
from uuid import uuid4

from conftest import make_case

OPS_PASSWORD = "OpsManager-Password-123!"


def _make_ops_manager(client, headers, username="sync-ops"):
    response = client.post("/api/users", headers=headers, json={
        "username": username, "password": OPS_PASSWORD, "full_name": "مدیر عملیات همگام‌سازی",
        "role": "OPERATIONS_MANAGER"})
    assert response.status_code == 201, response.text
    token = client.post("/api/auth/login", json={"username": username, "password": OPS_PASSWORD}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _make_category(client, headers, name):
    response = client.post("/api/categories", headers=headers, json={
        "name": name, "expense_type": "VARIABLE", "amount_editable": True, "is_active": True})
    assert response.status_code == 201, response.text
    return response.json()


def _add_expense(client, headers, case_id, category_id, amount, occurred_at="2026-11-10T10:00:00+03:30"):
    response = client.post("/api/expenses", headers=headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case_id, "category_id": category_id,
        "amount_rial": amount, "occurred_at": occurred_at})
    assert response.status_code == 201, response.text
    return response.json()


def _add_receipt(client, headers, case_id, amount):
    response = client.post("/api/receipts", headers=headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case_id, "amount_rial": amount,
        "receipt_type": "CASH", "occurred_at": "2026-11-12T10:00:00+03:30"})
    assert response.status_code == 201, response.text
    return response.json()


def test_sync_bootstrap_etag_304_gzip_and_cache_headers(client, admin_headers):
    case = make_case(client, admin_headers, tractor_plate="11-111ب11", notes="long note " * 100)
    headers = {**admin_headers, "Accept-Encoding": "gzip"}
    first = client.get("/api/sync/bootstrap", headers=headers)
    assert first.status_code == 200
    assert first.headers.get("content-encoding") == "gzip"
    assert first.headers.get("cache-control") == "private, no-cache"
    vary = first.headers.get("vary", "").lower()
    assert "authorization" in vary and "x-system" in vary
    etag = first.headers.get("etag")
    assert etag and etag.startswith('W/"')
    assert any(c["id"] == case["id"] for c in first.json()["cases"])

    # The payload changes only the moving server_time between identical requests, so the ETag stays.
    second = client.get("/api/sync/bootstrap", headers=admin_headers)
    assert second.status_code == 200
    assert second.headers.get("etag") == etag
    assert second.json()["server_time"] != first.json()["server_time"]

    not_modified = client.get("/api/sync/bootstrap", headers={**headers, "If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert not_modified.headers.get("etag") == etag
    assert not_modified.headers.get("cache-control") == "private, no-cache"
    # Weak comparison also accepts the quoted strong form and weak tags from proxies.
    assert client.get("/api/sync/bootstrap", headers={**admin_headers, "If-None-Match": etag[2:]}).status_code == 304

    time.sleep(0.02)
    new_case = make_case(client, admin_headers, tractor_plate="22-222ب22")
    changed = client.get("/api/sync/bootstrap", headers={**admin_headers, "If-None-Match": etag})
    assert changed.status_code == 200
    assert changed.headers.get("etag") != etag
    assert any(c["id"] == new_case["id"] for c in changed.json()["cases"])
    assert client.get("/api/sync/bootstrap", headers={**admin_headers, "If-None-Match": 'W/"other"'}).status_code == 200


def test_incremental_sync_sends_only_changed_rows(client, admin_headers):
    category = _make_category(client, admin_headers, "دسته همگام‌سازی")
    first = make_case(client, admin_headers, tractor_plate="31-311ب31", notes="first")
    second = make_case(client, admin_headers, tractor_plate="32-322ب32", notes="second")
    first_expense = _add_expense(client, admin_headers, first["id"], category["id"], 100000)
    _add_expense(client, admin_headers, second["id"], category["id"], 200000)

    full = client.get("/api/sync/bootstrap", headers=admin_headers).json()
    assert full["incremental"] is False
    assert full["deleted_case_ids"] == [] and full["deleted_expense_ids"] == []
    assert full["deleted_receipt_ids"] == [] and full["deleted_category_ids"] == []
    cursor = full["server_time"]

    time.sleep(0.02)
    driver = client.post("/api/drivers", headers=admin_headers, json={
        "full_name": "راننده تازه", "mobile": "09120000011"}).json()
    third_expense = _add_expense(client, admin_headers, first["id"], category["id"], 50000)
    delta = client.get("/api/sync/bootstrap", headers=admin_headers, params={"since": cursor})
    assert delta.status_code == 200
    data = delta.json()
    assert data["incremental"] is True and data["server_time"] > cursor
    assert [c["id"] for c in data["cases"]] == [first["id"]]
    # Only the new expense/document/driver rows travel, not every unchanged row of the changed case.
    assert [e["id"] for e in data["expenses"]] == [third_expense["id"]]
    assert [d["id"] for d in data["drivers"]] == [driver["id"]]
    assert data["owners"] == [] and data["categories"] == [] and data["attachments"] == []
    assert data["deleted_case_ids"] == [] and data["deleted_expense_ids"] == []

    update = client.patch(f"/api/cases/{second['id']}", headers=admin_headers,
                          json={"version": 1, "notes": "changed after cursor"})
    assert update.status_code == 200, update.text
    delta2 = client.get("/api/sync/bootstrap", headers=admin_headers, params={"since": data["server_time"]}).json()
    assert [c["id"] for c in delta2["cases"]] == [second["id"]]
    assert delta2["cases"][0]["notes"] == "changed after cursor"
    assert delta2["expenses"] == [] and delta2["drivers"] == []
    assert full["cases"][0]["id"] in {first["id"], second["id"]}


def test_incremental_sync_returns_deletion_ids_and_pending_changes(client, admin_headers):
    ops_headers = _make_ops_manager(client, admin_headers)
    category = _make_category(client, admin_headers, "دسته حذف‌شدنی")
    keep = make_case(client, admin_headers, tractor_plate="41-411ب41")
    pending_case = make_case(client, admin_headers, tractor_plate="42-422ب42")
    deleted_case = make_case(client, admin_headers, tractor_plate="43-433ب43")
    expense = _add_expense(client, admin_headers, keep["id"], category["id"], 120000)
    receipt = _add_receipt(client, admin_headers, keep["id"], 70000)

    full = client.get("/api/sync/bootstrap", headers=admin_headers).json()
    cursor = full["server_time"]
    time.sleep(0.02)

    assert client.delete(f"/api/expenses/{expense['id']}", headers=admin_headers).status_code == 200
    assert client.delete(f"/api/receipts/{receipt['id']}", headers=admin_headers).status_code == 200
    deactivated = client.patch(f"/api/categories/{category['id']}", headers=admin_headers, json={
        "name": category["name"], "expense_type": "VARIABLE", "amount_editable": True, "is_active": False})
    assert deactivated.status_code == 200, deactivated.text
    request = client.post(f"/api/cases/{pending_case['id']}/deletion-requests", headers=ops_headers,
                          json={"reason": "ثبت اشتباه"})
    assert request.status_code == 201, request.text

    delta = client.get("/api/sync/bootstrap", headers=admin_headers, params={"since": cursor}).json()
    assert expense["id"] in delta["deleted_expense_ids"]
    assert receipt["id"] in delta["deleted_receipt_ids"]
    assert category["id"] in delta["deleted_category_ids"]
    assert all(x["id"] != category["id"] for x in delta["categories"])
    assert expense["id"] not in {x["id"] for x in delta["expenses"]}
    by_id = {c["id"]: c for c in delta["cases"]}
    assert by_id[keep["id"]]["total_expenses_rial"] == 0
    assert by_id[keep["id"]]["total_receipts_rial"] == 0
    assert by_id[pending_case["id"]]["deletion_pending"] is True
    assert deleted_case["id"] not in by_id

    cursor2 = delta["server_time"]
    time.sleep(0.02)
    decided = client.post(f"/api/deletion-requests/{request.json()['id']}/decide", headers=admin_headers,
                          json={"approve": True, "note": "تأیید"})
    assert decided.status_code == 200 and decided.json()["status"] == "APPROVED"
    delta2 = client.get("/api/sync/bootstrap", headers=admin_headers, params={"since": cursor2}).json()
    assert pending_case["id"] in delta2["deleted_case_ids"]
    assert deleted_case["id"] not in delta2["deleted_case_ids"]
    assert pending_case["id"] not in {c["id"] for c in delta2["cases"]}

    cursor3 = delta2["server_time"]
    time.sleep(0.02)
    request2 = client.post(f"/api/cases/{deleted_case['id']}/deletion-requests", headers=ops_headers,
                           json={"reason": "تکراری"})
    assert request2.status_code == 201, request2.text
    assert client.post(f"/api/deletion-requests/{request2.json()['id']}/decide", headers=admin_headers,
                       json={"approve": True}).status_code == 200
    delta3 = client.get("/api/sync/bootstrap", headers=admin_headers, params={"since": cursor3}).json()
    assert deleted_case["id"] in delta3["deleted_case_ids"]
    # An old approved deletion is not sent again on every incremental poll.
    assert pending_case["id"] not in delta3["deleted_case_ids"]
