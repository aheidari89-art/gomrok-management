"""Sending acknowledged accounting batches to the desktop user and locking sent cases."""
from uuid import uuid4

from conftest import export_body, make_accountant, make_case

OPS_PASSWORD = 'OpsManager-Password-123!'


def make_ops_manager(client, headers, username='ops-manager'):
    r = client.post('/api/users', headers=headers, json={
        'username': username, 'password': OPS_PASSWORD, 'full_name': 'مدیر عملیات تست', 'role': 'OPERATIONS_MANAGER'})
    assert r.status_code == 201, r.text
    token = client.post('/api/auth/login', json={'username': username, 'password': OPS_PASSWORD}).json()['access_token']
    return r.json()['id'], {'Authorization': f'Bearer {token}'}


def ready_case_with_expense(client, admin_headers, category_id, plate, amount):
    owner = client.post('/api/owners', headers=admin_headers, json={
        'name': 'صاحب بار آزمایشی', 'mobile': '09120000001'}).json()
    driver = client.post('/api/drivers', headers=admin_headers, json={
        'full_name': 'راننده آزمایشی', 'mobile': '09120000002'}).json()
    case = make_case(client, admin_headers, tractor_plate=plate, cargo_owner_id=owner['id'], driver_id=driver['id'])
    client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category_id,
        'amount_rial': amount, 'occurred_at': '2026-11-08T11:00:00+03:30'})
    for version, target in ((1, 'IN_PROGRESS'), (2, 'READY_FOR_ACCOUNTING')):
        body = {'version': version, 'target': target}
        if target == 'READY_FOR_ACCOUNTING':
            body['no_pending_local_operations'] = True
        r = client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json=body)
        assert r.status_code == 200, r.text
    return case, owner


def acknowledged_batch(client, admin_headers, accountant_headers, category_id, plate='81ب818-81', amount=120000):
    client.post('/api/banks', headers=admin_headers, json={
        'bank_name': 'بانک پرداخت', 'account_title': 'حساب پرداخت آزمایشی', 'account_number': '1234567890',
        'opening_balance_rial': 5000000})
    case, owner = ready_case_with_expense(client, admin_headers, category_id, plate, amount)
    exported = client.post('/api/accounting/export', headers=admin_headers,
                           json=export_body(client, admin_headers, [case['id']]))
    assert exported.status_code == 200, exported.text
    batch_id = exported.headers['x-export-batch-id']
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant_headers, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب پرداخت آزمایشی'}]})
    assert ack.status_code == 200, ack.text
    return case, owner, batch_id


def test_accountant_marks_batch_delivered_and_only_ops_manager_resends(client, admin_headers):
    _, accountant = make_accountant(client, admin_headers)
    case, _, batch_id = acknowledged_batch(client, admin_headers, accountant, make_category(client, admin_headers))
    _, ops = make_ops_manager(client, admin_headers)

    listed = client.get('/api/transfer/batches', headers=accountant)
    assert listed.status_code == 200, listed.text
    assert [b['id'] for b in listed.json()] == [batch_id]
    assert listed.json()[0]['transferred_at'] is None

    sent = client.post('/api/transfer/batches/send', headers=accountant, json={'batch_ids': [batch_id]})
    assert sent.status_code == 200, sent.text
    assert sent.json()[0]['acknowledged_by_name'] == 'حسابداری تست'
    assert sent.json()[0]['transferred_by_name'] == 'حسابداری تست'
    assert 'format' not in sent.json()[0]

    after = client.get('/api/transfer/batches', headers=accountant).json()[0]
    assert after['transferred_at'] and after['transferred_by_name'] == 'حسابداری تست'
    assert after['pc_acknowledged_at'] is None

    # The desktop user takes the existing ZIP/Excel from the accounting inbox and confirms receipt.
    inbox = client.get('/api/accounting/batches', headers=admin_headers).json()
    assert [b['id'] for b in inbox] == [batch_id] and inbox[0]['transferred_at']
    downloaded = client.get(f'/api/accounting/batches/{batch_id}/download', headers=admin_headers)
    assert downloaded.status_code == 200 and downloaded.content.startswith(b'PK')
    ack = client.post('/api/transfer/batches/acknowledge', headers=ops, json={'batch_ids': [batch_id]})
    assert ack.status_code == 200, ack.text
    assert ack.json()[0]['pc_acknowledged_by_name'] == 'مدیر عملیات تست'

    # Sending again needs the operations manager; the accountant is refused.
    again = client.post('/api/transfer/batches/send', headers=accountant, json={'batch_ids': [batch_id], 'resend': True})
    assert again.status_code == 403
    duplicate = client.post('/api/transfer/batches/send', headers=accountant, json={'batch_ids': [batch_id]})
    assert duplicate.status_code == 409
    resend = client.post('/api/transfer/batches/send', headers=ops, json={'batch_ids': [batch_id], 'resend': True})
    assert resend.status_code == 200
    detail = client.get('/api/transfer/batches', headers=ops).json()[0]
    assert detail['pc_acknowledged_at'] is None
    assert detail['transferred_by_name'] == 'مدیر عملیات تست'


def test_sent_case_is_read_only_for_everyone_except_operations_manager(client, admin_headers):
    _, accountant = make_accountant(client, admin_headers)
    case, _, batch_id = acknowledged_batch(client, admin_headers, accountant, make_category(client, admin_headers))
    _, ops = make_ops_manager(client, admin_headers)
    sent = client.post('/api/transfer/batches/send', headers=accountant, json={'batch_ids': [batch_id]})
    assert sent.status_code == 200, sent.text
    current = client.get(f"/api/cases/{case['id']}", headers=admin_headers).json()
    assert client.get('/api/sync/bootstrap', headers=admin_headers).json()['cases'][0]['sent_to_pc'] is True

    denied = client.patch(f"/api/cases/{case['id']}", headers=admin_headers,
                          json={'notes': 'تغییر مدیر', 'version': current['version']})
    assert denied.status_code == 403
    denied_accountant = client.patch(f"/api/cases/{case['id']}", headers=accountant,
                                     json={'notes': 'تغییر حسابدار', 'version': current['version']})
    assert denied_accountant.status_code == 403
    expense = current['expenses'][0]
    assert client.patch(f"/api/expenses/{expense['id']}", headers=admin_headers, json={
        'amount_rial': 5000, 'description': None, 'version': expense['version']}).status_code == 403
    assert client.delete(f"/api/expenses/{expense['id']}", headers=admin_headers).status_code == 403
    assert client.post(f"/api/cases/{case['id']}/status", headers=admin_headers,
                       json={'version': current['version'], 'target': 'CLOSED'}).status_code == 403
    assert client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': expense['category_id'],
        'amount_rial': 1000, 'occurred_at': '2026-11-09T11:00:00+03:30'}).status_code == 403

    # Editing the driver or cargo owner of a sent case is also blocked for non-operations-managers.
    driver_id = current['driver_id']
    owner_id = current['cargo_owner_id']
    assert client.patch(f'/api/drivers/{driver_id}', headers=admin_headers, json={'full_name': 'راننده تغییر یافته'}).status_code == 403
    assert client.patch(f'/api/drivers/{driver_id}', headers=accountant, json={'full_name': 'راننده تغییر یافته'}).status_code == 403
    assert client.patch(f'/api/owners/{owner_id}', headers=admin_headers, json={'name': 'صاحب بار تغییر یافته'}).status_code == 403
    assert client.patch(f'/api/owners/{owner_id}', headers=accountant, json={'name': 'صاحب بار تغییر یافته'}).status_code == 403
    assert client.patch(f'/api/drivers/{driver_id}', headers=ops, json={'full_name': 'راننده اصلاح مدیر عملیات'}).status_code == 200
    assert client.patch(f'/api/owners/{owner_id}', headers=ops, json={'name': 'صاحب بار اصلاح مدیر عملیات'}).status_code == 200

    allowed = client.patch(f"/api/cases/{case['id']}", headers=ops,
                           json={'notes': 'اصلاح مدیر عملیات', 'version': current['version']})
    assert allowed.status_code == 200, allowed.text


def test_sent_case_deletion_path_ops_manager_requests_and_admin_approves(client, admin_headers):
    _, accountant = make_accountant(client, admin_headers)
    case, _, batch_id = acknowledged_batch(client, admin_headers, accountant, make_category(client, admin_headers, 'هزینه حذف'))
    _, ops = make_ops_manager(client, admin_headers)
    sent = client.post('/api/transfer/batches/send', headers=accountant, json={'batch_ids': [batch_id]})
    assert sent.status_code == 200, sent.text

    # The admin cannot request deletion of a sent case (the lock), and the accountant is refused too.
    assert client.post(f"/api/cases/{case['id']}/deletion-requests", headers=admin_headers,
                       json={'reason': 'درخواست مدیر سیستم'}).status_code == 403
    assert client.post(f"/api/cases/{case['id']}/deletion-requests", headers=accountant,
                       json={'reason': 'درخواست حسابدار'}).status_code == 403

    # The operations manager requests deletion, and the admin approves without a lock dead-end.
    req = client.post(f"/api/cases/{case['id']}/deletion-requests", headers=ops, json={'reason': 'ثبت اشتباه'})
    assert req.status_code == 201, req.text
    assert client.get('/api/sync/bootstrap', headers=admin_headers).json()['cases'][0]['deletion_pending'] is True
    decided = client.post(f"/api/deletion-requests/{req.json()['id']}/decide", headers=admin_headers,
                          json={'approve': True, 'note': 'تأیید حذف'})
    assert decided.status_code == 200 and decided.json()['status'] == 'APPROVED'
    assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).status_code == 404



def make_category(client, headers, name='هزینه انتقال'):
    r = client.post('/api/categories', headers=headers, json={'name': name, 'expense_type': 'VARIABLE'})
    assert r.status_code == 201, r.text
    return r.json()['id']
