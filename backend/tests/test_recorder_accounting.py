"""A RECORDER sends their own ready cases to a chosen accountant; other users' cases and batches stay hidden."""
from conftest import make_accountant, make_case

RECORDER_PASSWORD = 'Recorder-Password-123!'


def make_recorder(client, admin_headers, username='recorder-accounting'):
    r = client.post('/api/users', headers=admin_headers, json={
        'username': username, 'password': RECORDER_PASSWORD, 'full_name': 'ثبت‌کننده حسابداری', 'role': 'RECORDER'})
    assert r.status_code == 201, r.text
    token = client.post('/api/auth/login', json={'username': username, 'password': RECORDER_PASSWORD}).json()['access_token']
    return {'Authorization': f'Bearer {token}'}


def ready_case_for(client, headers, plate='55ب555-55'):
    case = make_case(client, headers, tractor_plate=plate)
    started = client.post(f"/api/cases/{case['id']}/status", headers=headers, json={'version': 1, 'target': 'IN_PROGRESS'})
    assert started.status_code == 200, started.text
    ready = client.post(f"/api/cases/{case['id']}/status", headers=headers, json={
        'version': started.json()['version'], 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert ready.status_code == 200, ready.text
    return case


def test_recorder_sends_own_ready_case_to_chosen_accountant(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    a_id, a_h = make_accountant(client, admin_headers, 'acc-a')
    b_id, b_h = make_accountant(client, admin_headers, 'acc-b')
    case = ready_case_for(client, recorder)

    recipients = client.get('/api/accounting/recipients', headers=recorder)
    assert recipients.status_code == 200, recipients.text
    ids = [r['id'] for r in recipients.json()]
    assert a_id in ids and b_id in ids

    r = client.post('/api/accounting/export', headers=recorder, json={
        'case_ids': [case['id']], 'recipient_id': a_id, 'tags': ['ترانزیت'], 'notes': 'ارسال از ثبت‌کننده'})
    assert r.status_code == 200, r.text
    batch_id = r.headers['x-export-batch-id']

    batches = client.get('/api/accounting/batches', headers=recorder)
    assert batches.status_code == 200, batches.text
    assert [b['id'] for b in batches.json()] == [batch_id]
    assert batches.json()[0]['recipient_id'] == a_id
    assert batches.json()[0]['tags'] == ['ترانزیت']

    detail = client.get(f'/api/accounting/batches/{batch_id}', headers=recorder)
    assert detail.status_code == 200, detail.text
    assert [c['id'] for c in detail.json()['cases']] == [case['id']]
    download = client.get(f'/api/accounting/batches/{batch_id}/download', headers=recorder)
    assert download.status_code == 200 and download.content == r.content

    assert [b['id'] for b in client.get('/api/accounting/batches', headers=a_h).json()] == [batch_id]
    assert client.get('/api/accounting/batches', headers=b_h).json() == []
    assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).json()['status'] == 'EXPORTED'
    # Receipt confirmation stays with the accountant and the admin.
    assert client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=recorder, json={'notes': 'تأیید'}).status_code == 403


def test_recorder_export_requires_ready_case_and_valid_accountant(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    a_id, _ = make_accountant(client, admin_headers, 'acc-a')
    case = make_case(client, recorder, tractor_plate='66ب666-66')
    not_ready = client.post('/api/accounting/export', headers=recorder, json={'case_ids': [case['id']], 'recipient_id': a_id})
    assert not_ready.status_code == 409, not_ready.text
    me = client.get('/api/auth/me', headers=recorder).json()
    bad_recipient = client.post('/api/accounting/export', headers=recorder, json={'case_ids': [case['id']], 'recipient_id': me['id']})
    assert bad_recipient.status_code == 422, bad_recipient.text
    assert client.get('/api/accounting/batches', headers=recorder).json() == []


def test_recorder_cannot_send_or_see_other_users_cases_and_batches(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    a_id, _ = make_accountant(client, admin_headers, 'acc-a')
    admin_case = ready_case_for(client, admin_headers, '77ب777-77')
    denied = client.post('/api/accounting/export', headers=recorder, json={
        'case_ids': [admin_case['id']], 'recipient_id': a_id})
    assert denied.status_code == 404, denied.text
    assert client.get(f"/api/cases/{admin_case['id']}", headers=admin_headers).json()['status'] == 'READY_FOR_ACCOUNTING'

    exported = client.post('/api/accounting/export', headers=admin_headers, json={
        'case_ids': [admin_case['id']], 'recipient_id': a_id})
    assert exported.status_code == 200, exported.text
    batch_id = exported.headers['x-export-batch-id']
    assert client.get('/api/accounting/batches', headers=recorder).json() == []
    assert client.get(f'/api/accounting/batches/{batch_id}', headers=recorder).status_code == 404
    assert client.get(f'/api/accounting/batches/{batch_id}/download', headers=recorder).status_code == 404
