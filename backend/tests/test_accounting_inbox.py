from conftest import make_case, make_accountant


def ready_case(client, h, plate):
    case = make_case(client, h, tractor_plate=plate)
    client.post(f"/api/cases/{case['id']}/status", headers=h, json={'version': 1, 'target': 'IN_PROGRESS'})
    r = client.post(f"/api/cases/{case['id']}/status", headers=h,
                    json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert r.status_code == 200, r.text
    return case


def test_batch_goes_only_to_chosen_accountant_inbox_with_tags(client, admin_headers):
    a_id, a_h = make_accountant(client, admin_headers, 'acc-a')
    _, b_h = make_accountant(client, admin_headers, 'acc-b')
    case = ready_case(client, admin_headers, '11ب111-11')
    r = client.post('/api/accounting/export', headers=admin_headers,
                    json={'case_ids': [case['id']], 'recipient_id': a_id, 'tags': ['ترانزیت', 'آذر']})
    assert r.status_code == 200, r.text
    batch_id = r.headers['x-export-batch-id']
    inbox_a = client.get('/api/accounting/batches', headers=a_h).json()
    assert [b['id'] for b in inbox_a] == [batch_id] and inbox_a[0]['tags'] == ['ترانزیت', 'آذر']
    assert client.get('/api/accounting/batches', headers=b_h).json() == []
    assert client.get(f'/api/accounting/batches/{batch_id}', headers=b_h).status_code == 404
    assert client.get(f'/api/accounting/batches/{batch_id}/download', headers=b_h).status_code == 404
    assert len(client.get('/api/accounting/batches', params={'tag': 'آذر'}, headers=admin_headers).json()) == 1


def test_export_rejects_non_accountant_recipient(client, admin_headers):
    case = ready_case(client, admin_headers, '22ب222-22')
    me = client.get('/api/auth/me', headers=admin_headers).json()
    r = client.post('/api/accounting/export', headers=admin_headers, json={'case_ids': [case['id']], 'recipient_id': me['id']})
    assert r.status_code == 422


def test_trailer_deleted_only_after_admin_approves_accountant_request(client, admin_headers):
    a_id, a_h = make_accountant(client, admin_headers, 'acc-a')
    _, b_h = make_accountant(client, admin_headers, 'acc-b')
    case = ready_case(client, admin_headers, '33ب333-33')
    r = client.post('/api/accounting/export', headers=admin_headers, json={'case_ids': [case['id']], 'recipient_id': a_id})
    batch_id = r.headers['x-export-batch-id']
    assert client.post(f"/api/cases/{case['id']}/deletion-requests", headers=b_h, json={'reason': 'تکراری'}).status_code == 404
    req = client.post(f"/api/cases/{case['id']}/deletion-requests", headers=a_h, json={'reason': 'ثبت تکراری', 'batch_id': batch_id})
    assert req.status_code == 201, req.text
    assert client.post(f"/api/cases/{case['id']}/deletion-requests", headers=a_h, json={'reason': 'دوباره'}).status_code == 409
    assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).status_code == 200
    assert client.post(f"/api/deletion-requests/{req.json()['id']}/decide", headers=a_h, json={'approve': True}).status_code == 403
    ok = client.post(f"/api/deletion-requests/{req.json()['id']}/decide", headers=admin_headers, json={'approve': True})
    assert ok.status_code == 200 and ok.json()['status'] == 'APPROVED'
    assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).status_code == 404
    mine = client.get('/api/deletion-requests', headers=a_h).json()
    assert mine[0]['status'] == 'APPROVED' and mine[0]['case_number'] == case['case_number']


def test_rejected_request_keeps_trailer(client, admin_headers):
    a_id, a_h = make_accountant(client, admin_headers, 'acc-a')
    case = ready_case(client, admin_headers, '44ب444-44')
    client.post('/api/accounting/export', headers=admin_headers, json={'case_ids': [case['id']], 'recipient_id': a_id})
    req = client.post(f"/api/cases/{case['id']}/deletion-requests", headers=a_h, json={'reason': 'اشتباه'}).json()
    no = client.post(f"/api/deletion-requests/{req['id']}/decide", headers=admin_headers, json={'approve': False, 'note': 'معتبر است'})
    assert no.json()['status'] == 'REJECTED'
    assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).status_code == 200
