"""Data isolation between systems and object-level access checks within one system."""
from uuid import uuid4

from app.db.session import SessionLocal
from app.services.jobs import run_all_pending_jobs
from conftest import make_case, make_pdf, make_png

SYSTEM_ADMIN_PASSWORD = "System-Admin-123!"
MEMBER_PASSWORD = "Member-Password-123!"
CASE_TIME = "2026-11-08T10:00:00+03:30"


def _new_system(client, headers, label):
    slug = f"iso-{label}-{uuid4().hex[:6]}"
    username = f"admin-{slug}"
    created = client.post("/api/systems", headers=headers, json={
        "name": f"سیستم {label}", "slug": slug, "admin_full_name": f"مدیر {label}",
        "admin_username": username, "admin_password": SYSTEM_ADMIN_PASSWORD})
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={
        "username": username, "password": SYSTEM_ADMIN_PASSWORD, "system": slug})
    assert login.status_code == 200, login.text
    auth = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return created.json(), auth, login.json(), slug


def _member(client, admin_headers, slug, role, label):
    username = f"{label}-{uuid4().hex[:6]}"
    created = client.post("/api/users", headers=admin_headers, json={
        "username": username, "password": MEMBER_PASSWORD, "full_name": f"{label} {role}", "role": role})
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={
        "username": username, "password": MEMBER_PASSWORD, "system": slug})
    assert login.status_code == 200, login.text
    return created.json(), {"Authorization": f"Bearer {login.json()['access_token']}"}


def _created(response, status=201):
    assert response.status_code == status, response.text
    return response.json()


def _ready_case(client, headers, case):
    current = client.get(f"/api/cases/{case['id']}", headers=headers).json()
    for target in ("IN_PROGRESS", "READY_FOR_ACCOUNTING"):
        body = {"version": current["version"], "target": target}
        if target == "READY_FOR_ACCOUNTING":
            body["no_pending_local_operations"] = True
        changed = client.post(f"/api/cases/{case['id']}/status", headers=headers, json=body)
        assert changed.status_code == 200, changed.text
        current = changed.json()
    return current


def _seed_objects(client, headers, tag):
    driver = _created(client.post("/api/drivers", headers=headers,
                                  json={"full_name": f"راننده {tag}", "mobile": "09120000000"}))
    owner = _created(client.post("/api/owners", headers=headers,
                                 json={"name": f"صاحب بار {tag}", "mobile": "09121111111"}))
    category = _created(client.post("/api/categories", headers=headers, json={
        "name": f"دسته {tag}", "expense_type": "VARIABLE", "amount_editable": True,
        "is_active": True, "sort_order": 1}))
    bank = _created(client.post("/api/banks", headers=headers, json={
        "bank_name": f"بانک {tag}", "account_title": f"حساب {tag}", "opening_balance_rial": 0}))
    bank_line = _created(client.post("/api/bank-lines", headers=headers, json={
        "bank_account": f"حساب {tag}", "occurred_at": "2026-11-08T09:00:00+03:30",
        "credit_rial": 250000, "description": f"ردیف بانکی {tag}"}))
    case = make_case(client, headers, driver_id=driver["id"], cargo_owner_id=owner["id"],
                     declaration_number=f"DEC-{tag}-{uuid4().hex[:6]}")
    expense = _created(client.post("/api/expenses", headers=headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "category_id": category["id"],
        "amount_rial": 150000, "occurred_at": "2026-11-08T10:05:00+03:30",
        "description": f"هزینه {tag}"}))
    receipt = _created(client.post("/api/receipts", headers=headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "amount_rial": 50000,
        "receipt_type": "CASH", "occurred_at": "2026-11-08T10:06:00+03:30",
        "description": f"واریزی {tag}"}))
    attachment_bytes = make_pdf(f"doc-{tag}")
    attachment = _created(client.post(
        f"/api/cases/{case['id']}/attachments", headers=headers,
        files={"file": (f"{tag}.pdf", attachment_bytes, "application/pdf")}))
    return {"driver": driver, "owner": owner, "category": category, "bank": bank,
            "line": bank_line, "case": case, "expense": expense, "receipt": receipt,
            "attachment": attachment, "attachment_bytes": attachment_bytes}


def test_two_systems_cannot_see_or_change_each_others_data(client, admin_headers):
    system_a, headers_a, login_a, slug_a = _new_system(client, admin_headers, "a")
    system_b, headers_b, login_b, slug_b = _new_system(client, admin_headers, "b")
    a = _seed_objects(client, headers_a, "A")
    b = _seed_objects(client, headers_b, "B")

    # Every list endpoint returns only the objects of the caller's own system.
    for url, key in (("/api/cases", "case"), ("/api/drivers", "driver"), ("/api/owners", "owner"),
                     ("/api/categories", "category"), ("/api/banks", "bank"), ("/api/bank-lines", "line")):
        ids_a = {row["id"] for row in client.get(url, headers=headers_a).json()}
        ids_b = {row["id"] for row in client.get(url, headers=headers_b).json()}
        assert a[key]["id"] in ids_a and b[key]["id"] not in ids_a, url
        assert b[key]["id"] in ids_b and a[key]["id"] not in ids_b, url

    # Sync and global search use the same system database.
    sync_a = client.get("/api/sync/bootstrap", headers=headers_a).json()
    sync_b = client.get("/api/sync/bootstrap", headers=headers_b).json()
    assert [row["id"] for row in sync_a["cases"]] == [a["case"]["id"]]
    assert [row["id"] for row in sync_b["cases"]] == [b["case"]["id"]]
    assert {row["id"] for row in sync_a["expenses"]} == {a["expense"]["id"]}
    assert {row["id"] for row in sync_a["attachments"]} == {a["attachment"]["id"]}
    assert b["attachment"]["id"] not in {row["id"] for row in sync_a["attachments"]}
    declaration_a = a["case"]["declaration_number"]
    assert client.get("/api/search", params={"q": declaration_a}, headers=headers_a).json()["total_count"] >= 1
    assert client.get("/api/search", params={"q": declaration_a}, headers=headers_b).json()["total_count"] == 0

    # Saved search filters with the same name stay separate per system.
    filter_a = _created(client.post("/api/search/saved-filters", headers=headers_a,
                                    json={"name": "فیلتر مشترک", "filters": {"q": "DEC-A"}}), status=200)
    filter_b = _created(client.post("/api/search/saved-filters", headers=headers_b,
                                    json={"name": "فیلتر مشترک", "filters": {"q": "DEC-B"}}), status=200)
    assert filter_a["id"] != filter_b["id"]
    assert [row["id"] for row in client.get("/api/search/saved-filters", headers=headers_a).json()] == [filter_a["id"]]
    assert [row["id"] for row in client.get("/api/search/saved-filters", headers=headers_b).json()] == [filter_b["id"]]
    assert client.delete(f"/api/search/saved-filters/{filter_a['id']}", headers=headers_b).status_code == 404
    assert client.delete(f"/api/search/saved-filters/{filter_b['id']}", headers=headers_a).status_code == 404

    # A token from system B cannot read or change any object of system A.
    case_a = a["case"]
    cross_requests = [
        ("get", f"/api/cases/{case_a['id']}", {}),
        ("get", f"/api/cases/{case_a['id']}/expenses", {}),
        ("get", f"/api/cases/{case_a['id']}/receipts", {}),
        ("get", f"/api/attachments/{a['attachment']['id']}", {}),
        ("patch", f"/api/cases/{case_a['id']}", {"json": {"version": case_a["version"], "notes": "cross"}}),
        ("post", f"/api/cases/{case_a['id']}/status", {"json": {"version": case_a["version"], "target": "IN_PROGRESS"}}),
        ("patch", f"/api/expenses/{a['expense']['id']}",
         {"json": {"amount_rial": 1, "description": "cross", "version": a["expense"]["version"]}}),
        ("delete", f"/api/expenses/{a['expense']['id']}", {}),
        ("patch", f"/api/receipts/{a['receipt']['id']}",
         {"json": {"amount_rial": 1, "receipt_type": "CASH", "version": a["receipt"]["version"]}}),
        ("delete", f"/api/receipts/{a['receipt']['id']}", {}),
        ("patch", f"/api/drivers/{a['driver']['id']}", {"json": {"full_name": "نام تغییرکرده"}}),
        ("patch", f"/api/owners/{a['owner']['id']}", {"json": {"name": "نام تغییرکرده"}}),
        ("patch", f"/api/categories/{a['category']['id']}",
         {"json": {"name": "دسته تغییرکرده", "expense_type": "VARIABLE"}}),
        ("patch", f"/api/banks/{a['bank']['id']}", {"json": {"version": a["bank"]["version"], "note": "cross"}}),
        ("patch", f"/api/bank-lines/{a['line']['id']}",
         {"json": {"version": a["line"]["version"], "description": "cross"}}),
        ("delete", f"/api/bank-lines/{a['line']['id']}", {}),
        ("put", f"/api/reports/receivables-aging/follow-up/{case_a['id']}", {"json": {"status": "CALLED"}}),
        ("post", f"/api/cases/{case_a['id']}/deletion-requests", {"json": {"reason": "cross"}}),
        ("delete", f"/api/auth/sessions/{login_a['session_id']}", {}),
    ]
    for method, url, kwargs in cross_requests:
        response = getattr(client, method)(url, headers=headers_b, **kwargs)
        assert response.status_code == 404, (method, url, response.status_code, response.text)
    cross_upload = client.post(f"/api/cases/{case_a['id']}/attachments", headers=headers_b,
                               files={"file": ("cross.png", make_png("cross"), "image/png")})
    assert cross_upload.status_code == 404, cross_upload.text

    # A tenant admin cannot manage another system or its members.
    assert client.patch(f"/api/systems/{system_b['id']}", headers=headers_a,
                        json={"is_active": False}).status_code == 403
    assert client.get(f"/api/systems/{system_b['id']}/members", headers=headers_a).status_code == 403

    # The A data is still intact after all cross-system attempts.
    after = client.get(f"/api/cases/{case_a['id']}", headers=headers_a).json()
    assert after["status"] == "OPEN" and after["notes"] in (None, "")
    assert after["expense_count"] == 1 and after["attachment_count"] == 1
    expense_after = client.get(f"/api/cases/{case_a['id']}/expenses", headers=headers_a).json()
    assert expense_after[0]["amount_rial"] == 150000
    receipt_after = client.get(f"/api/cases/{case_a['id']}/receipts", headers=headers_a).json()
    assert receipt_after[0]["amount_rial"] == 50000
    downloaded = client.get(f"/api/attachments/{a['attachment']['id']}", headers=headers_a)
    assert downloaded.status_code == 200 and downloaded.content == a["attachment_bytes"]
    bank_line_after = next(row for row in client.get("/api/bank-lines", headers=headers_a).json()
                           if row["id"] == a["line"]["id"])
    assert bank_line_after["description"] == "ردیف بانکی A"
    assert next(row for row in client.get("/api/drivers", headers=headers_a).json()
                if row["id"] == a["driver"]["id"])["full_name"] == "راننده A"
    assert next(row for row in client.get("/api/owners", headers=headers_a).json()
                if row["id"] == a["owner"]["id"])["name"] == "صاحب بار A"
    assert next(row for row in client.get("/api/categories", headers=headers_a).json()
                if row["id"] == a["category"]["id"])["name"] == "دسته A"
    assert next(row for row in client.get("/api/banks", headers=headers_a).json()
                if row["id"] == a["bank"]["id"])["bank_name"] == "بانک A"

    # Queued accounting exports, their tags, batches and deletion requests stay inside each system.
    accountant_a, accountant_a_h = _member(client, headers_a, slug_a, "ACCOUNTING", "acc")
    accountant_b, accountant_b_h = _member(client, headers_b, slug_b, "ACCOUNTING", "acc")
    _ready_case(client, headers_a, case_a)
    _ready_case(client, headers_b, b["case"])
    job_a = _created(client.post("/api/accounting/export/jobs", headers=headers_a, json={
        "case_ids": [case_a["id"]], "recipient_id": accountant_a["id"], "tags": ["محرمانه-A"]}), status=202)
    job_b = _created(client.post("/api/accounting/export/jobs", headers=headers_b, json={
        "case_ids": [b["case"]["id"]], "recipient_id": accountant_b["id"], "tags": ["محرمانه-B"]}), status=202)
    jobs_a = client.get("/api/accounting/export/jobs", headers=headers_a).json()
    jobs_b = client.get("/api/accounting/export/jobs", headers=headers_b).json()
    assert [row["id"] for row in jobs_a["items"]] == [job_a["id"]] and jobs_a["total"] == 1
    assert [row["id"] for row in jobs_b["items"]] == [job_b["id"]] and jobs_b["total"] == 1
    for suffix in ("", "/download"):
        assert client.get(f"/api/accounting/export/jobs/{job_a['id']}{suffix}", headers=headers_b).status_code == 404
        assert client.get(f"/api/accounting/export/jobs/{job_b['id']}{suffix}", headers=headers_a).status_code == 404
    assert run_all_pending_jobs(SessionLocal) == 2
    done_a = client.get(f"/api/accounting/export/jobs/{job_a['id']}", headers=headers_a).json()
    done_b = client.get(f"/api/accounting/export/jobs/{job_b['id']}", headers=headers_b).json()
    assert done_a["status"] == "DONE" and done_a["batch_id"]
    assert done_b["status"] == "DONE" and done_b["batch_id"]
    batch_a_id, batch_b_id = done_a["batch_id"], done_b["batch_id"]
    assert client.get(f"/api/accounting/export/jobs/{job_a['id']}/download", headers=accountant_a_h).status_code == 200
    assert client.get(f"/api/accounting/export/jobs/{job_b['id']}/download", headers=accountant_b_h).status_code == 200
    assert client.get(f"/api/accounting/export/jobs/{job_a['id']}/download", headers=headers_b).status_code == 404
    assert client.get(f"/api/accounting/export/jobs/{job_b['id']}/download", headers=headers_a).status_code == 404
    assert [(row["id"], row["tags"]) for row in client.get("/api/accounting/batches", headers=headers_a).json()] == [
        (batch_a_id, ["محرمانه-A"])]
    assert [(row["id"], row["tags"]) for row in client.get("/api/accounting/batches", headers=headers_b).json()] == [
        (batch_b_id, ["محرمانه-B"])]
    assert client.get("/api/accounting/batches", params={"tag": "محرمانه-A"}, headers=headers_b).json() == []
    assert client.get("/api/accounting/batches", params={"tag": "محرمانه-B"}, headers=headers_a).json() == []
    for headers in (accountant_b_h, headers_b):
        assert client.get(f"/api/accounting/batches/{batch_a_id}", headers=headers).status_code == 404
        assert client.get(f"/api/accounting/batches/{batch_a_id}/download", headers=headers).status_code == 404
        assert client.post(f"/api/accounting/batches/{batch_a_id}/acknowledge", headers=headers,
                           json={"payments": []}).status_code == 404
    assert client.get(f"/api/accounting/batches/{batch_b_id}", headers=headers_a).status_code == 404
    assert client.get(f"/api/accounting/batches/{batch_b_id}/download", headers=headers_a).status_code == 404
    assert client.post(f"/api/accounting/batches/{batch_b_id}/acknowledge", headers=headers_a,
                       json={"payments": []}).status_code == 404

    deletion_a = _created(client.post(f"/api/cases/{case_a['id']}/deletion-requests", headers=accountant_a_h,
                                      json={"reason": "cross-A", "batch_id": batch_a_id}))
    deletion_b = _created(client.post(f"/api/cases/{b['case']['id']}/deletion-requests", headers=accountant_b_h,
                                      json={"reason": "cross-B", "batch_id": batch_b_id}))
    assert [row["id"] for row in client.get("/api/deletion-requests", headers=headers_a).json()] == [
        deletion_a["id"]]
    assert [row["id"] for row in client.get("/api/deletion-requests", headers=headers_b).json()] == [
        deletion_b["id"]]
    assert client.post(f"/api/deletion-requests/{deletion_b['id']}/decide", headers=headers_a,
                       json={"approve": True}).status_code == 404
    assert client.post(f"/api/deletion-requests/{deletion_a['id']}/decide", headers=headers_b,
                       json={"approve": True}).status_code == 404
    assert client.get(f"/api/cases/{case_a['id']}", headers=headers_a).json()["status"] == "EXPORTED"

    # Changing only the X-System header cannot switch a signed token to another system.
    assert client.get(f"/api/cases/{case_a['id']}",
                      headers={**headers_b, "X-System": slug_a}).status_code == 404
    platform = client.get("/api/cases", headers={**admin_headers, "X-System": slug_b})
    assert platform.status_code == 200 and platform.json() == []

    # A refresh token is valid only in the system that created it.
    assert client.post("/api/auth/refresh", json={
        "refresh_token": login_a["refresh_token"], "system": slug_b}).status_code == 401
    assert client.post("/api/auth/refresh", json={
        "refresh_token": login_a["refresh_token"]}).status_code == 401
    assert client.post("/api/auth/refresh", json={
        "refresh_token": login_a["refresh_token"], "system": slug_a}).status_code == 200


def test_objects_are_accessible_only_to_their_owner_and_allowed_roles(client, admin_headers):
    system, admin_h, _, slug = _new_system(client, admin_headers, "roles")
    r1, r1_h = _member(client, admin_h, slug, "RECORDER", "r1")
    r2, r2_h = _member(client, admin_h, slug, "RECORDER", "r2")
    acc1, acc1_h = _member(client, admin_h, slug, "ACCOUNTING", "acc1")
    acc2, acc2_h = _member(client, admin_h, slug, "ACCOUNTING", "acc2")

    category = _created(client.post("/api/categories", headers=admin_h, json={
        "name": "دسته سند مالکیت", "expense_type": "VARIABLE", "amount_editable": True, "is_active": True}))
    _created(client.post("/api/banks", headers=admin_h, json={
        "bank_name": "بانک مالکیت", "account_title": "حساب مالکیت", "opening_balance_rial": 500000}))

    case = make_case(client, r1_h, declaration_number="OWNER-ONLY-1")
    expense = _created(client.post("/api/expenses", headers=r1_h, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "category_id": category["id"],
        "amount_rial": 150000, "occurred_at": "2026-11-08T10:05:00+03:30", "description": "هزینه مالک"}))
    receipt = _created(client.post("/api/receipts", headers=r1_h, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "amount_rial": 50000,
        "receipt_type": "CASH", "occurred_at": "2026-11-08T10:06:00+03:30", "description": "واریزی مالک"}))
    attachment_bytes = make_png("owner-only-doc")
    attachment = _created(client.post(
        f"/api/cases/{case['id']}/attachments", headers=r1_h,
        files={"file": ("doc.png", attachment_bytes, "image/png")}))

    # Lists, search, reports and sync of the second recorder never include the first recorder's case.
    assert client.get("/api/cases", headers=r2_h).json() == []
    sync_r2 = client.get("/api/sync/bootstrap", headers=r2_h).json()
    assert sync_r2["cases"] == [] and sync_r2["expenses"] == [] and sync_r2["attachments"] == []
    search = client.get("/api/search", params={"q": "OWNER-ONLY-1"}, headers=r2_h).json()
    assert search["total_count"] == 0
    assert client.get("/api/search", params={"q": "OWNER-ONLY-1"}, headers=r1_h).json()["total_count"] >= 1
    assert client.get("/api/reports/cases", params={"case_ids": case["id"]}, headers=r2_h).json() == []

    # Another recorder cannot read or change the case or any object attached to it.
    other_requests = [
        ("get", f"/api/cases/{case['id']}", {}),
        ("get", f"/api/cases/{case['id']}/expenses", {}),
        ("get", f"/api/cases/{case['id']}/receipts", {}),
        ("get", f"/api/attachments/{attachment['id']}", {}),
        ("patch", f"/api/cases/{case['id']}", {"json": {"version": case["version"], "notes": "hack"}}),
        ("post", f"/api/cases/{case['id']}/status", {"json": {"version": case["version"], "target": "IN_PROGRESS"}}),
        ("patch", f"/api/expenses/{expense['id']}", {"json": {"amount_rial": 1, "version": expense["version"]}}),
        ("delete", f"/api/expenses/{expense['id']}", {}),
        ("patch", f"/api/receipts/{receipt['id']}",
         {"json": {"amount_rial": 1, "receipt_type": "CASH", "version": receipt["version"]}}),
        ("delete", f"/api/receipts/{receipt['id']}", {}),
        ("put", f"/api/reports/receivables-aging/follow-up/{case['id']}", {"json": {"status": "CALLED"}}),
    ]
    for method, url, kwargs in other_requests:
        response = getattr(client, method)(url, headers=r2_h, **kwargs)
        expected = 403 if url.startswith("/api/reports/") else 404
        assert response.status_code == expected, (method, url, response.status_code, response.text)

    assert client.post("/api/expenses", headers=r2_h, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "category_id": category["id"],
        "amount_rial": 1000, "occurred_at": CASE_TIME}).status_code == 404
    assert client.post("/api/receipts", headers=r2_h, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "amount_rial": 1000,
        "receipt_type": "CASH", "occurred_at": CASE_TIME}).status_code == 404
    assert client.post(f"/api/cases/{case['id']}/attachments", headers=r2_h,
                       files={"file": ("other.png", make_png("other"), "image/png")}).status_code == 404

    # An accountant cannot open or change an unfinished case that was not created for them.
    assert client.get(f"/api/cases/{case['id']}", headers=acc1_h).status_code == 404
    early_followup = client.put(f"/api/reports/receivables-aging/follow-up/{case['id']}", headers=acc1_h,
                                json={"status": "CALLED"})
    assert early_followup.status_code == 404, early_followup.text

    # After the case is ready, another recorder still cannot export it, directly or through the queue.
    _ready_case(client, admin_h, case)
    export_body = {"case_ids": [case["id"]], "recipient_id": acc1["id"], "tags": ["محرمانه-R1"]}
    assert client.post("/api/accounting/export", headers=r2_h, json=export_body).status_code == 404
    assert client.post("/api/accounting/export/jobs", headers={**r2_h, "Idempotency-Key": "r2-cross-export-1"},
                       json=export_body).status_code == 404

    # The case owner can queue its export; only the sender and the recipient can read the result.
    queued = client.post("/api/accounting/export/jobs", headers={**r1_h, "Idempotency-Key": "r1-export-1"},
                         json=export_body)
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["id"]
    jobs_r1 = client.get("/api/accounting/export/jobs", headers=r1_h).json()
    jobs_r2 = client.get("/api/accounting/export/jobs", headers=r2_h).json()
    assert [row["id"] for row in jobs_r1["items"]] == [job_id] and jobs_r1["total"] == 1
    assert jobs_r2["items"] == [] and jobs_r2["total"] == 0
    assert client.get(f"/api/accounting/export/jobs/{job_id}", headers=r2_h).status_code == 404
    assert client.get(f"/api/accounting/export/jobs/{job_id}/download", headers=r2_h).status_code == 404
    assert run_all_pending_jobs(SessionLocal) == 1
    done = client.get(f"/api/accounting/export/jobs/{job_id}", headers=r1_h).json()
    assert done["status"] == "DONE" and done["batch_id"]
    batch_id = done["batch_id"]
    assert client.get(f"/api/accounting/export/jobs/{job_id}", headers=acc1_h).status_code == 200
    assert client.get(f"/api/accounting/export/jobs/{job_id}/download", headers=r1_h).status_code == 200
    assert client.get(f"/api/accounting/export/jobs/{job_id}/download", headers=acc1_h).status_code == 200
    assert client.get(f"/api/accounting/export/jobs/{job_id}/download", headers=acc2_h).status_code == 404
    assert client.get(f"/api/accounting/export/jobs/{job_id}/download", headers=r2_h).status_code == 404

    # The sender and recipient can open the batch and its tags; other users cannot.
    assert [(row["id"], row["tags"]) for row in client.get("/api/accounting/batches", headers=r1_h).json()] == [
        (batch_id, ["محرمانه-R1"])]
    for headers in (acc2_h, r2_h):
        assert client.get("/api/accounting/batches", headers=headers).json() == []
        assert client.get("/api/accounting/batches", params={"tag": "محرمانه-R1"}, headers=headers).json() == []
        assert client.get(f"/api/accounting/batches/{batch_id}", headers=headers).status_code == 404
        assert client.get(f"/api/accounting/batches/{batch_id}/download", headers=headers).status_code == 404
    for headers in (r1_h, acc1_h):
        assert client.get(f"/api/accounting/batches/{batch_id}", headers=headers).json()["tags"] == ["محرمانه-R1"]
        assert client.get(f"/api/accounting/batches/{batch_id}/download", headers=headers).status_code == 200
    assert client.post(f"/api/accounting/batches/{batch_id}/acknowledge", headers=acc2_h,
                       json={"payments": []}).status_code == 404

    # After acknowledgement, another accountant still cannot send the batch to the desktop.
    acknowledged = client.post(f"/api/accounting/batches/{batch_id}/acknowledge", headers=acc1_h, json={
        "payments": [{"case_id": case["id"], "bank_account": "حساب مالکیت"}]})
    assert acknowledged.status_code == 200, acknowledged.text
    assert client.get("/api/transfer/batches", headers=acc2_h).json() == []
    assert client.post("/api/transfer/batches/send", headers=acc2_h,
                       json={"batch_ids": [batch_id]}).status_code == 404

    # The recipient accountant can save the follow-up of the exported case.
    followup = client.put(f"/api/reports/receivables-aging/follow-up/{case['id']}", headers=acc1_h,
                          json={"status": "CALLED"})
    assert followup.status_code == 200, followup.text
    assert followup.json()["followup_status"] == "CALLED"

    # Only the recipient accountant may request deletion; other users cannot list, request or decide it.
    deletion_body = {"reason": "ثبت تکراری", "batch_id": batch_id}
    assert client.post(f"/api/cases/{case['id']}/deletion-requests", headers=acc2_h,
                       json=deletion_body).status_code == 404
    assert client.post(f"/api/cases/{case['id']}/deletion-requests", headers=r2_h,
                       json=deletion_body).status_code == 403
    deletion = _created(client.post(f"/api/cases/{case['id']}/deletion-requests", headers=acc1_h,
                                    json=deletion_body))
    assert [row["id"] for row in client.get("/api/deletion-requests", headers=acc1_h).json()] == [deletion["id"]]
    assert client.get("/api/deletion-requests", headers=acc2_h).json() == []
    for headers in (acc1_h, acc2_h, r2_h):
        assert client.post(f"/api/deletion-requests/{deletion['id']}/decide", headers=headers,
                           json={"approve": True}).status_code == 403
    approved = client.post(f"/api/deletion-requests/{deletion['id']}/decide", headers=admin_h,
                           json={"approve": True})
    assert approved.status_code == 200 and approved.json()["status"] == "APPROVED"
    assert client.get("/api/deletion-requests", headers=acc1_h).json()[0]["status"] == "APPROVED"
    assert client.get(f"/api/cases/{case['id']}", headers=admin_h).status_code == 404
