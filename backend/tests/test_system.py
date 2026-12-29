import io
import zipfile
from uuid import uuid4


def create_category(client, headers, **overrides):
    data = {'name': 'هزینه آزمایشی', 'expense_type': 'FIXED', 'default_amount_rial': 125000,
            'amount_editable': False, 'requires_attachment': False, 'is_active': True, 'sort_order': 1}
    data.update(overrides)
    r = client.post('/api/categories', json=data, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_login_and_role_protection(client, admin_headers):
    me = client.get('/api/auth/me', headers=admin_headers)
    assert me.status_code == 200 and me.json()['role'] == 'ADMIN'
    denied = client.get('/api/users')
    assert denied.status_code == 401
    created = client.post('/api/users', headers=admin_headers, json={
        'username': 'acc1', 'password': 'Accounting-Password-123!', 'full_name': 'حسابدار آزمایشی', 'role': 'ACCOUNTING'
    })
    assert created.status_code == 201
    login = client.post('/api/auth/login', json={'username': 'acc1', 'password': 'Accounting-Password-123!'})
    token = login.json()['access_token']
    assert client.get('/api/users', headers={'Authorization': f'Bearer {token}'}).status_code == 403


def test_repeated_tractor_plate_is_allowed_and_searchable(client, admin_headers):
    from conftest import make_case
    one = make_case(client, admin_headers, entry_at='2026-11-07T10:00:00+03:30')
    two = make_case(client, admin_headers, entry_at='2026-11-08T10:00:00+03:30')
    assert one['tractor_plate'] == two['tractor_plate']
    assert one['id'] != two['id'] and one['case_number'] != two['case_number']
    results = client.get('/api/cases?q=42-649', headers=admin_headers)
    assert results.status_code == 200 and len(results.json()) == 2
    by_number = client.get(f"/api/cases?q={one['case_number']}", headers=admin_headers)
    assert len(by_number.json()) == 1


def test_fixed_expense_idempotency_and_snapshot_survives_tariff_change(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers)
    client_uuid = str(uuid4())
    payload = {'client_uuid': client_uuid, 'truck_case_id': case['id'], 'category_id': category['id'],
               'amount_rial': 999999, 'occurred_at': '2026-11-08T11:00:00+03:30'}
    first = client.post('/api/expenses', json=payload, headers=admin_headers)
    second = client.post('/api/expenses', json=payload, headers=admin_headers)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()['id'] == second.json()['id']
    assert first.json()['amount_rial'] == 125000
    category_update = {**category, 'default_amount_rial': 250000}
    changed = client.patch(f"/api/categories/{category['id']}", json=category_update, headers=admin_headers)
    assert changed.status_code == 200
    expenses = client.get(f"/api/cases/{case['id']}/expenses", headers=admin_headers).json()
    assert len(expenses) == 1 and expenses[0]['amount_rial'] == 125000
    assert expenses[0]['category_name'] == 'هزینه آزمایشی'


def test_negative_amount_rejected(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='هزینه منفی آزمایشی')
    response = client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': -1, 'occurred_at': '2026-11-08T11:00:00+03:30'
    })
    assert response.status_code == 422


def test_attachment_validation_link_and_duplicate(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='سنددار', requires_attachment=True, expense_type='VARIABLE', default_amount_rial=None)
    exp = client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 4000, 'occurred_at': '2026-11-08T11:00:00+03:30'
    }).json()
    from conftest import make_png
    png = make_png('fake-png-test-content')
    bad_case = make_case(client, admin_headers, tractor_plate='11-111ب11')
    wrong_link = client.post(f"/api/cases/{bad_case['id']}/attachments", headers=admin_headers,
                             data={'expense_id': exp['id']}, files={'file': ('receipt.png', io.BytesIO(png), 'image/png')})
    assert wrong_link.status_code == 422
    upload = client.post(f"/api/cases/{case['id']}/attachments", headers=admin_headers,
                         data={'expense_id': exp['id']}, files={'file': ('receipt.png', io.BytesIO(png), 'image/png')})
    assert upload.status_code == 201, upload.text
    duplicate = client.post(f"/api/cases/{case['id']}/attachments", headers=admin_headers,
                            data={'expense_id': exp['id']}, files={'file': ('another-name.png', io.BytesIO(png), 'image/png')})
    assert duplicate.status_code == 200 and duplicate.json()['duplicate'] is True
    downloaded = client.get(upload.json()['download_url'], headers=admin_headers)
    assert downloaded.status_code == 200 and downloaded.content == png


def test_accounting_export_zip_and_acknowledgement(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='سند الزامی', expense_type='VARIABLE', default_amount_rial=None, requires_attachment=True)
    exp = client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 98765, 'occurred_at': '2026-11-08T11:00:00+03:30'
    }).json()
    from conftest import make_png
    png = make_png('valid-enough-test-image')
    upload = client.post(f"/api/cases/{case['id']}/attachments", headers=admin_headers,
                         data={'expense_id': exp['id']}, files={'file': ('proof.png', io.BytesIO(png), 'image/png')})
    assert upload.status_code == 201
    ready_without_sync = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                                     json={'version': 1, 'target': 'IN_PROGRESS'})
    assert ready_without_sync.status_code == 200
    fail = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                       json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': False})
    assert fail.status_code == 409
    ready = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                        json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert ready.status_code == 200
    exported = client.post('/api/accounting/export', headers=admin_headers, json=__import__('conftest').export_body(client, admin_headers, [case['id']]))
    assert exported.status_code == 200, exported.text
    assert exported.headers['content-type'].startswith('application/zip')
    with zipfile.ZipFile(io.BytesIO(exported.content)) as zf:
        names = zf.namelist()
        assert any(name.endswith('/Accounting.xlsx') for name in names)
        assert any(name.endswith('/manifest.json') for name in names)
        assert any(name.endswith('proof.png') for name in names)
        manifest_name = next(n for n in names if n.endswith('/manifest.json'))
        assert b'98765' in zf.read(manifest_name)
    batch_id = exported.headers['x-export-batch-id']
    duplicate_export = client.post('/api/accounting/export', headers=admin_headers, json=__import__('conftest').export_body(client, admin_headers, [case['id']]))
    assert duplicate_export.status_code == 409
    bank = client.post('/api/banks', headers=admin_headers, json={
        'bank_name': 'ملت', 'account_title': 'حساب پرداخت آزمایشی', 'opening_balance_rial': 500000})
    assert bank.status_code == 201, bank.text
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=admin_headers, json={
        'notes': 'دریافت شد', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب پرداخت آزمایشی'}]})
    assert ack.status_code == 200 and ack.json()['status'] == 'ACKNOWLEDGED'


def test_optimistic_concurrency_prevents_silent_overwrite(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    first = client.patch(f"/api/cases/{case['id']}", headers=admin_headers, json={'version': 1, 'notes': 'اصلاح اول'})
    assert first.status_code == 200 and first.json()['version'] == 2
    stale = client.patch(f"/api/cases/{case['id']}", headers=admin_headers, json={'version': 1, 'notes': 'اصلاح قدیمی'})
    assert stale.status_code == 409


def test_required_attachment_blocks_ready_for_accounting(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='هزینه نیازمند مدرک', expense_type='VARIABLE', default_amount_rial=None, requires_attachment=True)
    client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 10, 'occurred_at': '2026-11-08T11:00:00+03:30'
    })
    client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json={'version': 1, 'target': 'IN_PROGRESS'})
    response = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                           json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert response.status_code == 422


def test_soft_delete_keeps_audit_history_and_excludes_expense_from_totals(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='هزینه قابل حذف')
    expense = client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 50, 'occurred_at': '2026-11-08T11:00:00+03:30'
    }).json()
    deleted = client.delete(f"/api/expenses/{expense['id']}", headers=admin_headers)
    assert deleted.status_code == 200 and deleted.json()['audit_logged'] is True
    detail = client.get(f"/api/cases/{case['id']}", headers=admin_headers).json()
    assert detail['expense_count'] == 0 and detail['total_expenses_rial'] == 0
    audit = client.get('/api/audit-logs?entity_type=Expense', headers=admin_headers).json()
    assert any(x['entity_id'] == expense['id'] and x['action'] == 'DELETE' for x in audit)


def test_report_excel_and_accounting_visibility(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='هزینه گزارش')
    client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 100, 'occurred_at': '2026-11-08T11:00:00+03:30'
    })
    report = client.get('/api/reports/export.xlsx?report_type=expenses', headers=admin_headers)
    assert report.status_code == 200
    assert report.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    # Accounting role cannot see operational cases before approval.
    user = client.post('/api/users', headers=admin_headers, json={
        'username': 'acc-reader', 'password': 'Account-Reader-123!', 'full_name': 'کاربر حسابداری', 'role': 'ACCOUNTING'
    }).json()
    token = client.post('/api/auth/login', json={'username': 'acc-reader', 'password': 'Account-Reader-123!'}).json()['access_token']
    headers = {'Authorization': f'Bearer {token}'}
    assert client.get('/api/cases', headers=headers).json() == []
    assert client.get(f"/api/cases/{case['id']}", headers=headers).status_code == 404


def test_offline_client_supplied_ids_are_idempotent_for_master_data_and_cases(client, admin_headers):
    from conftest import make_case
    driver_id = str(uuid4())
    driver_body = {'id': driver_id, 'full_name': 'راننده آفلاین آزمایشی', 'mobile': '09120000000'}
    d1 = client.post('/api/drivers', json=driver_body, headers=admin_headers)
    d2 = client.post('/api/drivers', json=driver_body, headers=admin_headers)
    assert d1.status_code == 201 and d2.status_code == 200 and d1.json()['id'] == d2.json()['id']
    owner_id = str(uuid4())
    owner_body = {'id': owner_id, 'name': 'صاحب بار آفلاین آزمایشی'}
    o1 = client.post('/api/owners', json=owner_body, headers=admin_headers)
    o2 = client.post('/api/owners', json=owner_body, headers=admin_headers)
    assert o1.status_code == 201 and o2.status_code == 200
    case_id = str(uuid4())
    body = {'id': case_id, 'tractor_plate': '77-777ق77', 'driver_id': driver_id, 'cargo_owner_id': owner_id,
            'entry_at': '2026-11-08T10:00:00+03:30'}
    c1 = client.post('/api/cases', json=body, headers=admin_headers)
    c2 = client.post('/api/cases', json=body, headers=admin_headers)
    assert c1.status_code == 201 and c2.status_code == 200 and c1.json()['id'] == c2.json()['id']


def test_refresh_token_rotation_and_session_revocation(client, admin_headers):
    login = client.post('/api/auth/login', json={'username': 'testadmin', 'password': 'TestAdmin-Password-123!'})
    assert login.status_code == 200
    body = login.json()
    assert body['refresh_token'] and body['session_id']
    old_refresh = body['refresh_token']
    access = body['access_token']
    refreshed = client.post('/api/auth/refresh', json={'refresh_token': old_refresh})
    assert refreshed.status_code == 200
    assert refreshed.json()['refresh_token'] != old_refresh
    replay = client.post('/api/auth/refresh', json={'refresh_token': old_refresh})
    assert replay.status_code == 401
    current_access = refreshed.json()['access_token']
    sessions = client.get('/api/auth/sessions', headers={'Authorization': f'Bearer {current_access}'})
    assert sessions.status_code == 200 and any(x['id'] == body['session_id'] and x['is_current'] for x in sessions.json())
    revoked = client.delete(f"/api/auth/sessions/{body['session_id']}", headers={'Authorization': f'Bearer {current_access}'})
    assert revoked.status_code == 200
    assert client.get('/api/auth/me', headers={'Authorization': f'Bearer {current_access}'}).status_code == 401


def test_last_admin_cannot_be_disabled_or_demoted(client, admin_headers):
    from app.models import User
    from app.db.session import SessionLocal
    with SessionLocal() as db:
        admin = db.query(User).filter(User.username == 'testadmin').one()
        admin_id = admin.id
    disabled = client.patch(f'/api/users/{admin_id}', headers=admin_headers, json={'is_active': False})
    assert disabled.status_code == 409
    demoted = client.patch(f'/api/users/{admin_id}', headers=admin_headers, json={'role': 'RECORDER'})
    assert demoted.status_code == 409


def test_login_throttle_locks_after_repeated_failures(client):
    for attempt in range(7):
        response = client.post('/api/auth/login', json={'username': 'testadmin', 'password': 'wrong-password'})
        assert response.status_code == 401
    locked = client.post('/api/auth/login', json={'username': 'testadmin', 'password': 'wrong-password'})
    assert locked.status_code == 429 and locked.headers.get('retry-after') == '900'
    correct = client.post('/api/auth/login', json={'username': 'testadmin', 'password': 'TestAdmin-Password-123!'})
    assert correct.status_code == 429


def test_accounting_export_is_idempotent_and_archive_is_retrievable(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json={'version': 1, 'target': 'IN_PROGRESS'})
    ready = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert ready.status_code == 200
    key = 'test-export-key-0001'
    first = client.post('/api/accounting/export', headers={**admin_headers, 'Idempotency-Key': key}, json=__import__('conftest').export_body(client, admin_headers, [case['id']]))
    assert first.status_code == 200
    batch_id = first.headers['x-export-batch-id']
    replay = client.post('/api/accounting/export', headers={**admin_headers, 'Idempotency-Key': key}, json=__import__('conftest').export_body(client, admin_headers, [case['id']]))
    assert replay.status_code == 200 and replay.headers.get('x-idempotent-replay') == 'true'
    assert replay.headers['x-export-batch-id'] == batch_id and replay.content == first.content
    downloaded = client.get(f'/api/accounting/batches/{batch_id}/download', headers=admin_headers)
    assert downloaded.status_code == 200 and downloaded.content == first.content
    wrong_replay = client.post('/api/accounting/export', headers={**admin_headers, 'Idempotency-Key': key}, json=__import__('conftest').export_body(client, admin_headers, ['different-case-id']))
    assert wrong_replay.status_code == 409


def test_login_username_is_case_normalized_and_any_password_is_accepted(client, admin_headers):
    # No password rules: even a one-character password is stored exactly as the admin typed it.
    weak_user = client.post('/api/users', headers=admin_headers, json={
        'username': 'WeakUser', 'password': '1', 'full_name': 'کاربر ضعیف', 'role': 'RECORDER'
    })
    assert weak_user.status_code == 201, weak_user.text
    assert client.post('/api/auth/login', json={'username': 'weakuser', 'password': '1'}).status_code == 200
    new_user = client.post('/api/users', headers=admin_headers, json={
        'username': 'MixedCase', 'password': 'Strong-Password-123!', 'full_name': 'کاربر استاندارد', 'role': 'RECORDER'
    })
    assert new_user.status_code == 201 and new_user.json()['username'] == 'mixedcase'
    signed_in = client.post('/api/auth/login', json={'username': 'MIXEDCASE', 'password': 'Strong-Password-123!'})
    assert signed_in.status_code == 200


def test_accounting_role_can_manage_entries_but_not_export_and_can_acknowledge(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json={'version': 1, 'target': 'IN_PROGRESS'})
    ready = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                        json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert ready.status_code == 200
    exported = client.post('/api/accounting/export', headers=admin_headers, json=__import__('conftest').export_body(client, admin_headers, [case['id']]))
    assert exported.status_code == 200
    batch_id = exported.headers['x-export-batch-id']
    _, headers = __import__('conftest').make_accountant(client, admin_headers)
    assert client.post('/api/cases', headers=headers, json={'tractor_plate': '22-222ب22', 'entry_at': '2026-11-08T10:00:00+03:30'}).status_code == 201
    assert client.post('/api/drivers', headers=headers, json={'full_name': 'راننده حسابداری'}).status_code == 201
    assert client.post('/api/categories', headers=headers, json={'name': 'دسته ممنوع', 'expense_type': 'VARIABLE'}).status_code == 403
    assert client.post('/api/accounting/export', headers=headers, json=__import__('conftest').export_body(client, admin_headers, [case['id']])).status_code == 403
    download = client.get(f'/api/accounting/batches/{batch_id}/download', headers=headers)
    assert download.status_code == 200 and download.content == exported.content
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=headers, json={'notes': 'بسته آزمایشی دریافت شد'})
    assert ack.status_code == 200 and ack.json()['status'] == 'ACKNOWLEDGED'


def test_locked_fixed_expense_amount_cannot_be_changed(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='ثابت غیرقابل‌ویرایش', amount_editable=False)
    expense = client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 999999, 'occurred_at': '2026-11-08T11:00:00+03:30'
    }).json()
    rejected = client.patch(f"/api/expenses/{expense['id']}", headers=admin_headers, json={
        'amount_rial': expense['amount_rial'] + 1, 'description': 'اصلاح', 'version': 1
    })
    assert rejected.status_code == 403
    allowed_description = client.patch(f"/api/expenses/{expense['id']}", headers=admin_headers, json={
        'amount_rial': expense['amount_rial'], 'description': 'توضیح جدید', 'version': 1
    })
    assert allowed_description.status_code == 200 and allowed_description.json()['amount_rial'] == expense['amount_rial']


def test_export_workbook_escapes_formula_like_user_content(client, admin_headers):
    from conftest import make_case
    from openpyxl import load_workbook
    case = make_case(client, admin_headers)
    driver = client.post('/api/drivers', headers=admin_headers, json={'full_name': '=HYPERLINK("https://bad.example","click")'}).json()
    update = client.patch(f"/api/cases/{case['id']}", headers=admin_headers, json={'version': 1, 'driver_id': driver['id']})
    assert update.status_code == 200
    client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json={'version': 2, 'target': 'IN_PROGRESS'})
    client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                json={'version': 3, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    exported = client.post('/api/accounting/export', headers=admin_headers, json=__import__('conftest').export_body(client, admin_headers, [case['id']]))
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as zf:
        workbook_name = next(n for n in zf.namelist() if n.endswith('/Accounting.xlsx'))
        workbook = load_workbook(io.BytesIO(zf.read(workbook_name)), data_only=False)
        cell = workbook['Trucks']['D2']
        assert cell.value.startswith("'=HYPERLINK") and cell.data_type == 's'


def test_expense_idempotency_key_rejects_changed_amount_payload(client, admin_headers):
    from conftest import make_case
    case = make_case(client, admin_headers)
    category = create_category(client, admin_headers, name='متغیر با شناسه کامل', expense_type='VARIABLE', default_amount_rial=None)
    client_uuid = str(uuid4())
    base = {'client_uuid': client_uuid, 'truck_case_id': case['id'], 'category_id': category['id'],
            'amount_rial': 500, 'occurred_at': '2026-11-08T11:00:00+03:30', 'description': 'هزینه اصلی'}
    first = client.post('/api/expenses', headers=admin_headers, json=base)
    replay_changed = client.post('/api/expenses', headers=admin_headers, json={**base, 'amount_rial': 900})
    assert first.status_code == 201
    assert replay_changed.status_code == 409


def test_api_security_headers_and_no_store(client):
    response = client.get('/api/health')
    assert response.status_code == 200
    assert response.headers.get('cache-control') == 'no-store'
    assert response.headers.get('x-content-type-options') == 'nosniff'
    assert response.headers.get('x-frame-options') == 'DENY'


def test_api_rate_limit_blocks_extra_requests(client, monkeypatch):
    import app.main as main
    from app.core.rate_limit import SlidingWindowLimiter

    monkeypatch.setattr(main.settings, 'rate_limit_per_minute', 3)
    monkeypatch.setattr(main, '_rate_limiter', SlidingWindowLimiter(3))

    responses = [client.get('/api/health') for _ in range(4)]
    assert [r.status_code for r in responses[:3]] == [200, 200, 200]
    assert responses[3].status_code == 429
    assert int(responses[3].headers['retry-after']) >= 1
    assert 'مجاز' in responses[3].json()['detail']


def test_api_heavy_route_has_a_stricter_limit(client, admin_headers, monkeypatch):
    import app.main as main
    from app.core.rate_limit import HEAVY_BUCKETS, SlidingWindowLimiter

    monkeypatch.setattr(main.settings, 'heavy_rate_limit_per_minute', 1)
    monkeypatch.setattr(main, '_heavy_limiters',
                        {name: SlidingWindowLimiter(1) for name in HEAVY_BUCKETS})

    first = client.get('/api/admin/backup', headers=admin_headers)
    blocked = client.get('/api/admin/backup', headers=admin_headers)
    normal = client.get('/api/health')

    assert first.status_code == 200
    assert blocked.status_code == 429
    assert int(blocked.headers['retry-after']) >= 1
    assert 'سنگین' in blocked.json()['detail']
    # The strict bucket must not affect ordinary API calls.
    assert normal.status_code == 200


def test_api_rate_limit_separates_clients_behind_a_proxy(client, monkeypatch):
    import app.main as main
    from app.core.rate_limit import SlidingWindowLimiter

    # The test client plays the role of nginx; its forwarded address is the user.
    monkeypatch.setattr(main.settings, 'rate_limit_per_minute', 2)
    monkeypatch.setattr(main.settings, 'trusted_proxies', 'testclient')
    monkeypatch.setattr(main, '_rate_limiter', SlidingWindowLimiter(2))

    first = client.get('/api/health', headers={'X-Forwarded-For': '203.0.113.5'})
    second = client.get('/api/health', headers={'X-Forwarded-For': '203.0.113.5'})
    blocked = client.get('/api/health', headers={'X-Forwarded-For': '203.0.113.5'})
    other = client.get('/api/health', headers={'X-Forwarded-For': '203.0.113.6'})
    assert [first.status_code, second.status_code, blocked.status_code, other.status_code] == [200, 200, 429, 200]


def test_audit_retention_policy_and_export(client, admin_headers):
    default = client.get('/api/audit-logs/retention', headers=admin_headers)
    assert default.status_code == 200
    assert default.json()['settings']['retention_days'] == 730

    changed = client.put('/api/audit-logs/retention', headers=admin_headers, json={'retention_days': 365})
    assert changed.status_code == 200
    assert changed.json()['settings']['retention_days'] == 365
    assert changed.json()['status']['retention_days'] == 365

    csv_export = client.get('/api/audit-logs/export?format=csv', headers=admin_headers)
    assert csv_export.status_code == 200
    assert 'text/csv' in csv_export.headers['content-type']
    assert 'attachment' in csv_export.headers['content-disposition']
    text = csv_export.content.decode('utf-8-sig')
    assert 'زمان' in text and 'UPDATE_AUDIT_RETENTION' in text

    # The export itself is an auditable action.
    rows = client.get('/api/audit-logs?action=EXPORT_AUDIT', headers=admin_headers).json()
    assert rows and rows[0]['action'] == 'EXPORT_AUDIT'

    json_export = client.get('/api/audit-logs/export?format=json&action=EXPORT_AUDIT', headers=admin_headers)
    assert json_export.status_code == 200
    assert all(item['action'] == 'EXPORT_AUDIT' for item in json_export.json())

    empty = client.get('/api/audit-logs', headers=admin_headers,
                       params={'from_date': '2000-01-01T00:00:00+00:00', 'to_date': '2000-01-02T00:00:00+00:00'})
    assert empty.status_code == 200 and empty.json() == []


def test_audit_export_requires_admin(client, admin_headers):
    from conftest import make_accountant
    _, accountant = make_accountant(client, admin_headers)
    assert client.get('/api/audit-logs/export', headers=accountant).status_code == 403
    assert client.get('/api/audit-logs/retention', headers=accountant).status_code == 403


def test_readiness_reports_each_dependency(client):
    response = client.get('/ready')
    assert response.status_code == 200
    body = response.json()
    assert body['status'] == 'ready'
    assert body['checks'] == {'database': 'connected', 'upload_dir': 'writable', 'export_dir': 'writable'}
    assert body['version']
    assert client.get('/api/health').json()['version'] == body['version']


def test_cors_preflight_allows_idempotency_header(client):
    response = client.options('/api/accounting/export', headers={
        'Origin': 'http://localhost:5173',
        'Access-Control-Request-Method': 'POST',
        'Access-Control-Request-Headers': 'authorization,content-type,idempotency-key',
    })
    assert response.status_code == 200
    allowed = response.headers.get('access-control-allow-headers', '').lower()
    assert 'idempotency-key' in allowed
    assert response.headers.get('access-control-allow-origin') == 'http://localhost:5173'


def test_idempotent_replays_do_not_disclose_another_recorders_data(client, admin_headers):
    from uuid import uuid4
    case_id = str(uuid4())
    first_user = client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-a', 'password': 'Recorder-A-Password-123!', 'full_name': 'ثبت کننده الف', 'role': 'RECORDER'
    }).json()
    second_user = client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-b', 'password': 'Recorder-B-Password-123!', 'full_name': 'ثبت کننده ب', 'role': 'RECORDER'
    }).json()
    token_a = client.post('/api/auth/login', json={'username': 'recorder-a', 'password': 'Recorder-A-Password-123!'}).json()['access_token']
    token_b = client.post('/api/auth/login', json={'username': 'recorder-b', 'password': 'Recorder-B-Password-123!'}).json()['access_token']
    headers_a = {'Authorization': f'Bearer {token_a}'}
    headers_b = {'Authorization': f'Bearer {token_b}'}
    case_body = {'id': case_id, 'tractor_plate': '55-555ب55', 'entry_at': '2026-11-09T10:00:00+03:30'}
    assert client.post('/api/cases', headers=headers_a, json=case_body).status_code == 201
    # A replay of the same client UUID must not reveal a case owned by another recorder.
    assert client.post('/api/cases', headers=headers_b, json=case_body).status_code == 404
    category = create_category(client, admin_headers, name='هزینه محرمانگی', expense_type='VARIABLE', default_amount_rial=None)
    expense_body = {'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'category_id': category['id'],
                    'amount_rial': 123, 'occurred_at': '2026-11-09T10:10:00+03:30'}
    assert client.post('/api/expenses', headers=headers_a, json=expense_body).status_code == 201
    # Even an exact idempotent retry must enforce the original case's access policy.
    assert client.post('/api/expenses', headers=headers_b, json=expense_body).status_code == 404


def test_import_review_can_update_driver_and_owner_with_audit(client, admin_headers):
    driver = client.post('/api/drivers', headers=admin_headers, json={
        'id': str(uuid4()), 'full_name': 'راننده اولیه', 'mobile': '09120000000'
    })
    owner = client.post('/api/owners', headers=admin_headers, json={
        'id': str(uuid4()), 'name': 'صاحب بار اولیه', 'mobile': '09121111111'
    })
    assert driver.status_code == 201 and owner.status_code == 201
    driver_update = client.patch(f"/api/drivers/{driver.json()['id']}", headers=admin_headers, json={
        'full_name': 'راننده اصلاح‌شده', 'mobile': '09123333333', 'national_code': None, 'notes': 'اصلاح پس از Import'
    })
    owner_update = client.patch(f"/api/owners/{owner.json()['id']}", headers=admin_headers, json={
        'name': 'صاحب بار اصلاح‌شده', 'mobile': '09124444444', 'economic_code': None,
        'national_id': None, 'notes': 'اصلاح پس از Import'
    })
    assert driver_update.status_code == 200 and driver_update.json()['full_name'] == 'راننده اصلاح‌شده'
    assert owner_update.status_code == 200 and owner_update.json()['name'] == 'صاحب بار اصلاح‌شده'


# ---- 0.3.7 ----
def test_user_code_modules_and_own_password(client, admin_headers):
    r = client.post('/api/users', headers=admin_headers, json={'username': 'rec1', 'password': 'Recorder-Pass-1234',
                    'full_name': 'ثبت کننده', 'role': 'RECORDER', 'allowed_modules': ['cases', 'expense']})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body['user_code'].startswith('U-') and body['allowed_modules'] == ['cases', 'expense']
    login = client.post('/api/auth/login', json={'username': 'rec1', 'password': 'Recorder-Pass-1234'})
    h = {'Authorization': f"Bearer {login.json()['access_token']}"}
    assert client.post('/api/auth/change-password', headers=h, json={'current_password': 'wrong', 'new_password': 'NewPassword-12345'}).status_code == 400
    assert client.post('/api/auth/change-password', headers=h, json={'current_password': 'Recorder-Pass-1234', 'new_password': 'NewPassword-12345'}).status_code == 200
    assert client.post('/api/auth/login', json={'username': 'rec1', 'password': 'NewPassword-12345'}).status_code == 200
    logs = client.get('/api/audit-logs?action=LOGIN', headers=admin_headers).json()
    assert any(x['username'] == 'rec1' for x in logs)


def test_user_modules_accept_subsections_and_reject_unknown(client, admin_headers):
    r = client.post('/api/users', headers=admin_headers, json={
        'username': 'sub1', 'password': 'Recorder-Pass-1234', 'full_name': 'کاربر زیربخش',
        'role': 'RECORDER', 'allowed_modules': ['reports', 'reports:bank', 'banks', 'banks:import']})
    assert r.status_code == 201, r.text
    assert r.json()['allowed_modules'] == ['banks', 'banks:import', 'reports', 'reports:bank']
    user_id = r.json()['id']
    patched = client.patch(f'/api/users/{user_id}', headers=admin_headers, json={
        'allowed_modules': ['reports:aging', 'reports']})
    assert patched.status_code == 200, patched.text
    assert patched.json()['allowed_modules'] == ['reports', 'reports:aging']
    bad = client.patch(f'/api/users/{user_id}', headers=admin_headers, json={'allowed_modules': ['reports:missing']})
    assert bad.status_code == 422


def _race_first_user_code(monkeypatch, module):
    """Make the first next-code read collide with the seeded admin code, then use real codes."""
    real_next = module.next_user_code
    calls = []

    def racing_next(db):
        calls.append(1)
        return 'U-0001' if len(calls) == 1 else real_next(db)

    monkeypatch.setattr(module, 'next_user_code', racing_next)
    return calls


def test_user_code_collision_retries_without_409(client, admin_headers, monkeypatch):
    from app.api import router as api_router
    calls = _race_first_user_code(monkeypatch, api_router)
    created = client.post('/api/users', headers=admin_headers, json={
        'username': 'race-user', 'password': 'Race-User-123!', 'full_name': 'کاربر هم‌زمان', 'role': 'RECORDER'})
    assert created.status_code == 201, created.text
    assert created.json()['user_code'] == 'U-0002' and len(calls) == 2


def test_system_member_user_code_collision_retries_without_409(client, admin_headers, monkeypatch):
    from app.api import systems as api_systems
    from app.services.tenancy import DEFAULT_SYSTEM_ID
    calls = _race_first_user_code(monkeypatch, api_systems)
    created = client.post(f'/api/systems/{DEFAULT_SYSTEM_ID}/members', headers=admin_headers, json={
        'username': 'race-member', 'password': 'Race-Member-123!', 'full_name': 'عضو هم‌زمان', 'role': 'RECORDER'})
    assert created.status_code == 201, created.text
    users = client.get('/api/users', headers=admin_headers).json()
    member = next(u for u in users if u['username'] == 'race-member')
    assert member['user_code'] == 'U-0002' and len(calls) == 2


def test_modules_admin_only_and_users_screen_stays_enabled(client, admin_headers):
    r = client.put('/api/settings/modules', headers=admin_headers, json={'modules': {'sync': {'enabled': False}, 'users': {'enabled': False}}})
    assert r.status_code == 200, r.text
    m = client.get('/api/settings/modules', headers=admin_headers).json()['modules']
    assert m['sync']['enabled'] is False and m['users']['enabled'] is True


def test_backup_filename_has_date_time(client, admin_headers):
    r = client.get('/api/admin/backup', headers=admin_headers)
    assert r.status_code == 200
    import re
    assert re.search(r'Gomrok-Backup-1\d{7}-\d{6}\.zip', r.headers['content-disposition'])


def test_jalali_conversion():
    from app.services.jalali import gregorian_to_jalali
    assert gregorian_to_jalali(2026, 11, 29) == (1405, 9, 8)
    assert gregorian_to_jalali(2025, 3, 21) == (1404, 1, 1)
