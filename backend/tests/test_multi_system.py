from pathlib import Path
from uuid import uuid4

from conftest import make_case
from app.core.config import settings

ADMIN = {"username": "testadmin", "password": "TestAdmin-Password-123!"}
SYSTEM_ADMIN_PASSWORD = "System-Admin-123!"


def _login(client, username, password, system=None, header_only=False):
    headers = {"X-System": system} if system and header_only else {}
    body = {"username": username, "password": password}
    if system and not header_only:
        body["system"] = system
    return client.post("/api/auth/login", json=body, headers=headers)


def _new_system(client, headers, **extra):
    slug = f"org-{uuid4().hex[:8]}"
    admin_username = f"admin-{slug}"
    payload = {
        "name": "شرکت آزمایشی", "slug": slug,
        "admin_full_name": "مدیر سیستم آزمایشی", "admin_username": admin_username,
        "admin_password": SYSTEM_ADMIN_PASSWORD, **extra,
    }
    response = client.post("/api/systems", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json(), admin_username


def _tenant_headers(client, system, admin_username):
    response = _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"])
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_system_has_its_own_database_and_users(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    assert system["slug"].startswith("org-") and system["is_default"] is False
    public = client.get("/api/auth/systems").json()
    assert {item["slug"] for item in public} >= {"default", system["slug"]}

    created = _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"])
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

    # The main admin is not a member of the new system and the new admin does not belong to the main system.
    assert _login(client, ADMIN["username"], ADMIN["password"], system=system["slug"]).status_code == 401
    assert _login(client, admin_username, SYSTEM_ADMIN_PASSWORD).status_code == 401

    # Login with the X-System header instead of the body field also selects the same database.
    by_header = _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"], header_only=True)
    assert by_header.status_code == 200, by_header.text
    header_auth = {"Authorization": f"Bearer {by_header.json()['access_token']}"}
    assert len(client.get("/api/cases", headers=header_auth).json()) == 1

    # A tenant token cannot be pointed at another system by changing only the header.
    cross = client.get("/api/cases", headers={**tenant_headers, "X-System": "default"})
    assert cross.status_code == 200 and cross.json()[0]["declaration_number"] == "TENANT-1"


def test_tenant_database_is_stamped_and_migrates_to_head(client, admin_headers):
    from app.services.tenancy import upgrade_tenant_databases

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    upgrade_tenant_databases()
    assert client.get("/api/users", headers=tenant_headers).status_code == 200


def test_users_belong_to_one_system_only(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)

    # A user of the main system cannot be copied/assigned into another system.
    copied = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers,
                         json={"username": "testadmin", "password": "Another-Pass-123!", "full_name": "کپی مدیر"})
    assert copied.status_code == 409
    duplicated_in_tenant = client.post("/api/users", headers=tenant_headers, json={
        "username": "testadmin", "password": "Another-Pass-123!", "full_name": "کپی مدیر", "role": "RECORDER"})
    assert duplicated_in_tenant.status_code == 409

    # A brand-new account is created inside the tenant database only.
    created = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers, json={
        "username": "building-accountant", "password": "Building-Pass-123!", "full_name": "حسابدار ساختمان",
        "role": "ACCOUNTING"})
    assert created.status_code == 201, created.text
    assert created.json()["role"] == "ACCOUNTING" and created.json()["username"] == "building-accountant"
    assert _login(client, "building-accountant", "Building-Pass-123!", system=system["slug"]).status_code == 200
    assert _login(client, "building-accountant", "Building-Pass-123!").status_code == 401
    default_usernames = {u["username"] for u in client.get("/api/users", headers=admin_headers).json()}
    tenant_usernames = {u["username"] for u in client.get("/api/users", headers=tenant_headers).json()}
    assert "building-accountant" not in default_usernames and "testadmin" not in tenant_usernames

    # The same username cannot be created in a second system.
    other, _ = _new_system(client, admin_headers)
    duplicate_other = client.post(f"/api/systems/{other['id']}/members", headers=admin_headers, json={
        "username": "building-accountant", "password": "Other-Pass-123!", "full_name": "کاربر تکراری", "role": "RECORDER"})
    assert duplicate_other.status_code == 409
    duplicate_default = client.post("/api/users", headers=admin_headers, json={
        "username": "building-accountant", "password": "Other-Pass-123!", "full_name": "کاربر تکراری", "role": "RECORDER"})
    assert duplicate_default.status_code == 409

    # Users created inside a tenant through the normal users API also appear in its membership list.
    local = client.post("/api/users", headers=tenant_headers, json={
        "username": "trailer-recorder", "password": "Trailer-Pass-123!", "full_name": "ثبت‌کننده تریلی", "role": "RECORDER"})
    assert local.status_code == 201, local.text
    members = client.get(f"/api/systems/{system['id']}/members", headers=admin_headers).json()
    assert {m["username"] for m in members} >= {admin_username, "building-accountant", "trailer-recorder"}
    assert "trailer-recorder" not in {u["username"] for u in client.get("/api/users", headers=admin_headers).json()}


def test_remove_member_and_tenant_error_isolation(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_admin_headers = _tenant_headers(client, system, admin_username)
    created = client.post(f"/api/systems/{system['id']}/members", headers=admin_headers, json={
        "username": "multi-accountant", "password": "Multi-Pass-123!", "full_name": "حسابدار سیستم",
        "role": "ACCOUNTING"}).json()
    user_id = created["user_id"]
    member_login = _login(client, "multi-accountant", "Multi-Pass-123!", system=system["slug"])
    assert member_login.status_code == 200, member_login.text
    member_headers = {"Authorization": f"Bearer {member_login.json()['access_token']}"}

    reported = client.post("/api/errors/client", headers=member_headers,
                           json={"message": "tenant-only-error", "source": "app"})
    assert reported.status_code == 200, reported.text
    tenant_errors = client.get("/api/admin/errors?status=all", headers=tenant_admin_headers).json()
    assert any(item["message"] == "tenant-only-error" for item in tenant_errors)
    default_errors = client.get("/api/admin/errors?status=all", headers=admin_headers).json()
    assert not any(item["message"] == "tenant-only-error" for item in default_errors)

    removed = client.delete(f"/api/systems/{system['id']}/members/{user_id}", headers=admin_headers)
    assert removed.status_code == 200, removed.text
    assert client.get("/api/cases", headers=member_headers).status_code == 401
    assert _login(client, "multi-accountant", "Multi-Pass-123!", system=system["slug"]).status_code == 401


def test_only_default_admin_manages_systems_and_inactive_system_is_blocked(client, admin_headers):
    plain_login = client.post("/api/users", headers=admin_headers, json={
        "username": "plain-user", "password": "Plain-Pass-123!", "full_name": "کاربر عادی", "role": "RECORDER"}).json()
    assert plain_login["id"]
    token = _login(client, "plain-user", "Plain-Pass-123!").json()["access_token"]
    plain_headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/systems", headers=plain_headers).status_code == 403
    assert client.post("/api/systems", headers=plain_headers, json={"name": "غیرمجاز"}).status_code == 403

    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
    assert client.get("/api/systems", headers=tenant_headers).status_code == 403

    off = client.patch(f"/api/systems/{system['id']}", headers=admin_headers, json={"is_active": False})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert client.get("/api/cases", headers=tenant_headers).status_code in {401, 403}
    assert _login(client, admin_username, SYSTEM_ADMIN_PASSWORD, system=system["slug"]).status_code == 403
    assert system["slug"] not in {item["slug"] for item in client.get("/api/auth/systems").json()}


def test_unknown_system_login_is_rejected(client):
    response = _login(client, ADMIN["username"], ADMIN["password"], system="no-such-system")
    assert response.status_code == 404


def test_tenant_documents_live_in_the_system_folder(client, admin_headers):
    system, admin_username = _new_system(client, admin_headers)
    tenant_headers = _tenant_headers(client, system, admin_username)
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
