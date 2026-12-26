"""Per-system editable titles: storage, permissions, isolation and output localization."""
import io
from uuid import uuid4

from openpyxl import load_workbook

from conftest import make_case
from app.db.session import SessionLocal
from app.models import SystemLabel
from app.services.labels import DEFAULT_LABELS, localize_text

ADMIN = {"username": "testadmin", "password": "TestAdmin-Password-123!"}
USER_PASSWORD = "Label-User-Pass-123!"


def _make_user(client, admin_headers, username, role):
    created = client.post("/api/users", headers=admin_headers, json={
        "username": username, "password": USER_PASSWORD, "full_name": f"کاربر {role}", "role": role})
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={"username": username, "password": USER_PASSWORD})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_labels_default_rows_and_edit_permissions(client, admin_headers):
    response = client.get("/api/system/labels", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["labels"] == DEFAULT_LABELS
    assert {item["key"] for item in body["items"]} == set(DEFAULT_LABELS)
    assert all(not item["customized"] and item["value"] == item["default_value"] for item in body["items"])
    with SessionLocal() as db:
        assert db.get(SystemLabel, "truck").value == "تریلی"

    recorder = _make_user(client, admin_headers, "labels-recorder", "RECORDER")
    ops = _make_user(client, admin_headers, "labels-ops", "OPERATIONS_MANAGER")
    assert client.get("/api/system/labels", headers=recorder).status_code == 200
    assert client.put("/api/system/labels", headers=recorder, json={"labels": {"truck": "x"}}).status_code == 403

    saved = client.put("/api/system/labels", headers=ops,
                       json={"labels": {"truck": "پروژه ساختمانی آقای حیدری"}})
    assert saved.status_code == 200, saved.text
    assert saved.json()["labels"]["truck"] == "پروژه ساختمانی آقای حیدری"
    assert any(item["key"] == "truck" and item["customized"] for item in saved.json()["items"])
    assert client.get("/api/system/labels", headers=admin_headers).json()["labels"]["truck"] == "پروژه ساختمانی آقای حیدری"

    # Empty value resets to default; unknown keys and too-long values are rejected.
    reset = client.put("/api/system/labels", headers=admin_headers, json={"labels": {"truck": ""}})
    assert reset.status_code == 200 and reset.json()["labels"]["truck"] == "تریلی"
    assert client.put("/api/system/labels", headers=admin_headers,
                      json={"labels": {"unknown_key": "x"}}).status_code == 422
    assert client.put("/api/system/labels", headers=admin_headers,
                      json={"labels": {"truck": "x" * 121}}).status_code == 422

    audit = client.get("/api/audit-logs?action=UPDATE_SYSTEM_LABELS", headers=admin_headers)
    assert audit.status_code == 200 and len(audit.json()) >= 2


def test_labels_apply_to_error_messages_and_excel_and_pdf(client, admin_headers):
    make_case(client, admin_headers, declaration_number="LABEL-1")
    default_pdf = client.get("/api/reports/export.pdf", headers=admin_headers)
    assert default_pdf.status_code == 200 and default_pdf.content.startswith(b"%PDF")

    custom = {"truck": "پروژه ساختمانی آقای حیدری", "case": "پروژه", "expense": "مخارج",
              "receipt": "دریافتی", "owner": "کارفرما", "driver": "راننده ویژه"}
    saved = client.put("/api/system/labels", headers=admin_headers, json={"labels": custom})
    assert saved.status_code == 200, saved.text

    # Backend error messages use the custom title.
    missing = client.get("/api/reports/export.pdf?case_ids=missing-case-id", headers=admin_headers)
    assert missing.status_code == 404
    assert "پروژه" in missing.json()["detail"]
    assert "پرونده" not in missing.json()["detail"]

    # PDF content changes when titles change (default labels stay untouched for other systems).
    custom_pdf = client.get("/api/reports/export.pdf", headers=admin_headers)
    assert custom_pdf.status_code == 200 and custom_pdf.content.startswith(b"%PDF")
    assert custom_pdf.content != default_pdf.content

    # Excel cells with Persian titles use the custom labels; technical headers stay unchanged.
    report = client.get("/api/reports/dashboard/export.xlsx", headers=admin_headers)
    assert report.status_code == 200, report.text
    workbook = load_workbook(io.BytesIO(report.content))
    cells = [cell.value for row in workbook["Cards"].iter_rows() for cell in row if isinstance(cell.value, str)]
    joined = " | ".join(cells)
    assert "مخارج" in joined or "پروژه" in joined
    assert "هزینه‌های" not in joined and "پرونده‌های" not in joined

    # Localization is single-pass and leaves unchanged defaults alone.
    assert localize_text("تریلی و پرونده", custom) == "پروژه ساختمانی آقای حیدری و پروژه"
    assert localize_text("تریلی", DEFAULT_LABELS) == "تریلی"


def _new_system(client, headers):
    slug = f"org-{uuid4().hex[:8]}"
    username = f"admin-{slug}"
    response = client.post("/api/systems", headers=headers, json={
        "name": "سازمان آزمایشی", "slug": slug, "admin_full_name": "مدیر سازمان",
        "admin_username": username, "admin_password": USER_PASSWORD})
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={
        "username": username, "password": USER_PASSWORD, "system": response.json()["slug"]})
    assert login.status_code == 200, login.text
    return response.json(), {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_labels_are_independent_per_system(client, admin_headers):
    system, tenant_headers = _new_system(client, admin_headers)
    assert client.get("/api/system/labels", headers=tenant_headers).json()["labels"] == DEFAULT_LABELS

    saved = client.put("/api/system/labels", headers=admin_headers,
                       json={"labels": {"truck": "پروژه اصلی"}})
    assert saved.status_code == 200
    assert client.get("/api/system/labels", headers=tenant_headers).json()["labels"]["truck"] == "تریلی"

    tenant_saved = client.put("/api/system/labels", headers=tenant_headers,
                              json={"labels": {"truck": "پروژه ساختمانی آقای حیدری"}})
    assert tenant_saved.status_code == 200, tenant_saved.text
    assert client.get("/api/system/labels", headers=tenant_headers).json()["labels"]["truck"] == "پروژه ساختمانی آقای حیدری"
    assert client.get("/api/system/labels", headers=admin_headers).json()["labels"]["truck"] == "پروژه اصلی"
    assert client.get("/api/system/labels", headers=tenant_headers).json()["labels"]["expense"] == "هزینه"
    assert system["slug"].startswith("org-")
