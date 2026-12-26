from pathlib import Path
from uuid import uuid4

from conftest import make_case
from app.core.config import settings

ADMIN = {"username": "testadmin", "password": "TestAdmin-Password-123!"}


def _login(client, username, password, system=None, header_only=False):
    headers = {"X-System": system} if system and header_only else {}
    body = {"username": username, "password": password}
    if system and not header_only:
        body["system"] = system
    return client.post("/api/auth/login", json=body, headers=headers)


def _new_system(client, headers, **extra):
    slug = f"org-{uuid4().hex[:8]}"
    response = client.post("/api/systems", headers=headers, json={"name": "شرکت آزمایشی", "slug": slug, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_system_has_its_own_database_and_data_is_separated(client, admin_headers):
    system = _new_system(client, admin_headers)
    assert system["slug"].startswith("org-") and system["is_default"] is False
    public = client.get("/api/auth/systems").json()
    assert {item["slug"] for item in public} >= {"default", system["slug"]}

    created = _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"])
    assert created.status_code == 200, created.text
    assert created.json()["system"]["slug"] == system["slug"]
    tenant_headers = {"Authorization": f"Bearer {created.json()['access_token']}"}

    make_case(client, tenant_headers, tractor_plate="77-777ب77", declaration_number="TENANT-1")
    tenant_cases = client.get("/api/cases", headers=tenant_headers).json()
    default_cases = client.get("/api/cases", headers=admin_headers).json()
    assert len(tenant_cases) == 1 and tenant_cases[0]["declaration_number"] == "TENANT-1"
    assert default_cases == []
    assert client.get("/api/sync/bootstrap", headers=tenant_headers).json()["cases"][0]["declaration_number"] == "TENANT-1"
    assert client.get("/api/sync/bootstrap", headers=admin_headers).json()["cases"] == []

    # Login with the X-System header instead of the body field also selects the same database.
    by_header = _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"], header_only=True)
    assert by_header.status_code == 200, by_header.text
    header_auth = {"Authorization": f"Bearer {by_header.json()['access_token']}"}
    assert len(client.get("/api/cases", headers=header_auth).json()) == 1

    # A tenant token cannot be pointed at another system by changing only the header.
    cross = client.get("/api/cases", headers={**tenant_headers, "X-System": "default"})
    assert cross.status_code == 200 and cross.json()[0]["declaration_number"] == "TENANT-1"


def test_assign_and_remove_member_and_tenant_error_isolation(client, admin_headers):
    system = _new_system(client, admin_headers)
    user_response = client.post("/api/users", headers=admin_headers, json={
        "username": "multi-accountant", "password": "Multi-Pass-123!", "full_name": "حسابدار چندسیستمی",
        "role": "ACCOUNTING"})
    assert user_response.status_code == 201, user_response.text
    user_id = user_response.json()["id"]

    assigned = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers,
                           json={"user_id": user_id, "role": "OPERATIONS_MANAGER"})
    assert assigned.status_code == 201, assigned.text
    assert assigned.json()["role"] == "OPERATIONS_MANAGER"
    members = client.get(f"/api/systems/{system['id']}/members", headers=admin_headers).json()
    assert {m["username"] for m in members} >= {"testadmin", "multi-accountant"}

    tenant_login = _login(client, "multi-accountant", "Multi-Pass-123!", system=system["slug"])
    assert tenant_login.status_code == 200, tenant_login.text
    tenant_headers = {"Authorization": f"Bearer {tenant_login.json()['access_token']}"}
    assert client.get("/api/cases", headers=tenant_headers).status_code == 200

    # Tenant admin sees the tenant's errors; the default admin does not.
    admin_tenant = _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"])
    tenant_admin_headers = {"Authorization": f"Bearer {admin_tenant.json()['access_token']}"}
    reported = client.post("/api/errors/client", headers=tenant_headers,
                           json={"message": "tenant-only-error", "source": "app"})
    assert reported.status_code == 200, reported.text
    tenant_errors = client.get("/api/admin/errors?status=all", headers=tenant_admin_headers).json()
    assert any(item["message"] == "tenant-only-error" for item in tenant_errors)
    default_errors = client.get("/api/admin/errors?status=all", headers=admin_headers).json()
    assert not any(item["message"] == "tenant-only-error" for item in default_errors)

    removed = client.delete(f"/api/systems/{system['id']}/members/{user_id}", headers=admin_headers)
    assert removed.status_code == 200, removed.text
    assert client.get("/api/cases", headers=tenant_headers).status_code == 401
    assert _login(client, "multi-accountant", "Multi-Pass-123!", system=system["slug"]).status_code == 401


def test_only_default_admin_manages_systems_and_inactive_system_is_blocked(client, admin_headers):
    accountant_id = client.post("/api/users", headers=admin_headers, json={
        "username": "plain-user", "password": "Plain-Pass-123!", "full_name": "کاربر عادی", "role": "RECORDER"}).json()["id"]
    plain_login = _login(client, "plain-user", "Plain-Pass-123!")
    plain_headers = {"Authorization": f"Bearer {plain_login.json()['access_token']}"}
    assert client.get("/api/systems", headers=plain_headers).status_code == 403
    assert client.post("/api/systems", headers=plain_headers, json={"name": "غیرمجاز"}).status_code == 403
    assert accountant_id

    system = _new_system(client, admin_headers)
    tenant_login = _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"]).json()
    tenant_headers = {"Authorization": f"Bearer {tenant_login['access_token']}"}
    assert client.get("/api/systems", headers=tenant_headers).status_code == 403

    off = client.patch(f"/api/systems/{system['id']}", headers=admin_headers, json={"is_active": False})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert client.get("/api/cases", headers=tenant_headers).status_code in {401, 403}
    assert _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"]).status_code == 403
    assert system["slug"] not in {item["slug"] for item in client.get("/api/auth/systems").json()}


def test_unknown_system_login_is_rejected(client):
    response = _login(client, ADMIN["username"], ADMIN["password"], system="no-such-system")
    assert response.status_code == 404


def test_tenant_documents_live_in_the_system_folder(client, admin_headers):
    system = _new_system(client, admin_headers)
    tenant_login = _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"]).json()
    tenant_headers = {"Authorization": f"Bearer {tenant_login['access_token']}"}
    case = make_case(client, tenant_headers, tractor_plate="88-888ب88", declaration_number="TENANT-DOC")
    uploaded = client.post(f"/api/cases/{case['id']}/attachments", headers=tenant_headers,
                           files={"file": ("doc.pdf", b"%PDF-1.4 tenant document", "application/pdf")})
    assert uploaded.status_code == 201, uploaded.text
    attachment = uploaded.json()
    downloaded = client.get(attachment["download_url"], headers=tenant_headers)
    assert downloaded.status_code == 200 and downloaded.content == b"%PDF-1.4 tenant document"
    assert client.get(attachment["download_url"], headers=admin_headers).status_code == 404
    folder = Path(settings.systems_dir) / system["slug"] / "documents" / case["case_number"]
    assert folder.is_dir() and any(folder.iterdir())
    assert Path(settings.systems_dir).is_dir()
