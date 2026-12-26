"""The accountant picks the paying bank account per truck when acknowledging a batch.

The selected account must keep a non-negative real balance: opening balance
plus statement credits minus statement debits. A failed acknowledgement must
leave the batch, expenses and bank statement unchanged.
"""
from uuid import uuid4

from conftest import export_body, make_accountant, make_case


def make_category(client, headers, name):
    r = client.post('/api/categories', headers=headers, json={'name': name, 'expense_type': 'VARIABLE'})
    assert r.status_code == 201, r.text
    return r.json()['id']


def make_bank(client, headers, title, opening=0, active=True):
    r = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک آزمون', 'account_title': title, 'opening_balance_rial': opening, 'is_active': active})
    assert r.status_code == 201, r.text
    return r.json()


def add_expense(client, headers, case_id, category_id, amount):
    r = client.post('/api/expenses', headers=headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'category_id': category_id,
        'amount_rial': amount, 'occurred_at': '2026-11-08T11:00:00+03:30'})
    assert r.status_code == 201, r.text
    return r.json()


def ready_case(client, headers, plate, category_id=None, amount=None):
    case = make_case(client, headers, tractor_plate=plate)
    if amount is not None:
        add_expense(client, headers, case['id'], category_id, amount)
    for version, target in ((1, 'IN_PROGRESS'), (2, 'READY_FOR_ACCOUNTING')):
        body = {'version': version, 'target': target}
        if target == 'READY_FOR_ACCOUNTING':
            body['no_pending_local_operations'] = True
        r = client.post(f"/api/cases/{case['id']}/status", headers=headers, json=body)
        assert r.status_code == 200, r.text
    return case


def bank_balances(client, headers):
    return {b['account_title']: b['balance_rial'] for b in client.get('/api/banks', headers=headers).json()}


def export_cases(client, headers, cases):
    exported = client.post('/api/accounting/export', headers=headers,
                           json=export_body(client, headers, [c['id'] for c in cases]))
    assert exported.status_code == 200, exported.text
    return exported.headers['x-export-batch-id'], exported.headers['x-export-batch-number']


def test_acknowledge_assigns_bank_per_truck_and_updates_real_balance(client, admin_headers):
    category = make_category(client, admin_headers, 'هزینه بانکی ۱')
    make_bank(client, admin_headers, 'حساب پرداخت اول', opening=500000)
    make_bank(client, admin_headers, 'حساب پرداخت دوم', opening=1000000)
    assert client.post('/api/bank-lines', headers=admin_headers, json={
        'bank_account': 'حساب پرداخت اول', 'occurred_at': '2026-11-01T09:00:00+03:30',
        'credit_rial': 100000}).status_code == 201
    assert client.post('/api/bank-lines', headers=admin_headers, json={
        'bank_account': 'حساب پرداخت دوم', 'occurred_at': '2026-11-01T09:00:00+03:30',
        'debit_rial': 50000}).status_code == 201
    assert bank_balances(client, admin_headers) == {'حساب پرداخت اول': 600000, 'حساب پرداخت دوم': 950000}

    case_a = ready_case(client, admin_headers, '10-101ب10', category, 125000)
    add_expense(client, admin_headers, case_a['id'], category, 75000)
    case_b = ready_case(client, admin_headers, '20-202ب20', category, 100000)
    batch_id, batch_number = export_cases(client, admin_headers, [case_a, case_b])
    _, accountant = make_accountant(client, admin_headers)
    payments = [
        {'case_id': case_a['id'], 'bank_account': 'حساب پرداخت اول'},
        {'case_id': case_b['id'], 'bank_account': 'حساب پرداخت دوم'},
    ]
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant,
                      json={'notes': 'تأیید حسابدار', 'payments': payments})
    assert ack.status_code == 200, ack.text
    assert ack.json()['status'] == 'ACKNOWLEDGED'
    assert {p['case_id']: p['amount_rial'] for p in ack.json()['payments']} == {
        case_a['id']: 200000, case_b['id']: 100000}

    assert bank_balances(client, accountant) == {'حساب پرداخت اول': 400000, 'حساب پرداخت دوم': 850000}
    first_lines = client.get('/api/bank-lines', headers=accountant, params={'bank_account': 'حساب پرداخت اول'}).json()
    payment_line = next(line for line in first_lines if line['debit_rial'] == 200000)
    assert payment_line['reference'] == batch_number
    assert case_a['case_number'] in payment_line['description']
    second_lines = client.get('/api/bank-lines', headers=accountant, params={'bank_account': 'حساب پرداخت دوم'}).json()
    assert [(line['debit_rial'], line['reference']) for line in second_lines if line['reference'] == batch_number] == [(100000, batch_number)]

    for case, title in ((case_a, 'حساب پرداخت اول'), (case_b, 'حساب پرداخت دوم')):
        expenses = client.get(f"/api/cases/{case['id']}/expenses", headers=admin_headers).json()
        assert expenses and {e['bank_account'] for e in expenses} == {title}
    detail = client.get(f'/api/accounting/batches/{batch_id}', headers=accountant).json()
    assert detail['status'] == 'ACKNOWLEDGED'
    assert {c['id']: c['bank_account'] for c in detail['cases']} == {
        case_a['id']: 'حساب پرداخت اول', case_b['id']: 'حساب پرداخت دوم'}

    # An idempotent retry must not withdraw the money a second time.
    retry = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant,
                        json={'notes': 'تأیید حسابدار', 'payments': payments})
    assert retry.status_code == 200
    assert bank_balances(client, accountant) == {'حساب پرداخت اول': 400000, 'حساب پرداخت دوم': 850000}


def test_accountant_cannot_edit_or_delete_trailer_payment_lines(client, admin_headers):
    category = make_category(client, admin_headers, 'هزینه بانکی ۴')
    make_bank(client, admin_headers, 'حساب پرداخت', opening=500000)
    case = ready_case(client, admin_headers, '70-707ب70', category, 120000)
    batch_id, _ = export_cases(client, admin_headers, [case])
    _, accountant = make_accountant(client, admin_headers)
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب پرداخت'}]})
    assert ack.status_code == 200, ack.text
    payment = next(line for line in client.get('/api/bank-lines', headers=accountant).json()
                   if line['trailer_payment'])

    patch = client.patch(f"/api/bank-lines/{payment['id']}", headers=accountant, json={
        'debit_rial': 1000, 'version': payment['version']})
    assert patch.status_code == 403
    delete = client.delete(f"/api/bank-lines/{payment['id']}", headers=accountant)
    assert delete.status_code == 403
    still = next(line for line in client.get('/api/bank-lines', headers=accountant).json()
                 if line['id'] == payment['id'])
    assert still['debit_rial'] == 120000 and still['version'] == payment['version']
    assert bank_balances(client, accountant)['حساب پرداخت'] == 380000

    # Manual statement lines of the accountant stay editable and deletable.
    manual = client.post('/api/bank-lines', headers=accountant, json={
        'bank_account': 'حساب پرداخت', 'occurred_at': '2026-11-02T09:00:00+03:30', 'credit_rial': 50000})
    assert manual.status_code == 201, manual.text
    manual_line = manual.json()
    assert manual_line['trailer_payment'] is False
    edited = client.patch(f"/api/bank-lines/{manual_line['id']}", headers=accountant, json={
        'credit_rial': 60000, 'version': manual_line['version']})
    assert edited.status_code == 200, edited.text
    assert client.delete(f"/api/bank-lines/{manual_line['id']}", headers=accountant).status_code == 200

    # The admin can still correct an acknowledgement line.
    admin_patch = client.patch(f"/api/bank-lines/{payment['id']}", headers=admin_headers, json={
        'debit_rial': 110000, 'version': payment['version']})
    assert admin_patch.status_code == 200, admin_patch.text


def test_acknowledge_blocks_negative_balance_and_leaves_no_partial_changes(client, admin_headers):
    category = make_category(client, admin_headers, 'هزینه بانکی ۲')
    make_bank(client, admin_headers, 'حساب کم‌مانده', opening=200000)
    make_bank(client, admin_headers, 'حساب دیگر', opening=500000)
    case_a = ready_case(client, admin_headers, '30-303ب30', category, 150000)
    case_b = ready_case(client, admin_headers, '40-404ب40', category, 150000)
    batch_id, _ = export_cases(client, admin_headers, [case_a, case_b])
    _, accountant = make_accountant(client, admin_headers)

    blocked = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [
            {'case_id': case_a['id'], 'bank_account': 'حساب کم‌مانده'},
            {'case_id': case_b['id'], 'bank_account': 'حساب کم‌مانده'},
        ]})
    assert blocked.status_code == 409, blocked.text
    detail = blocked.json()['detail']
    assert 'منفی می‌شود' in detail and 'حساب کم‌مانده' in detail

    # The batch, expenses and bank statement stay exactly as they were.
    assert client.get(f'/api/accounting/batches/{batch_id}', headers=accountant).json()['status'] == 'DELIVERED'
    assert bank_balances(client, accountant) == {'حساب کم‌مانده': 200000, 'حساب دیگر': 500000}
    assert client.get('/api/bank-lines', headers=admin_headers, params={'bank_account': 'حساب کم‌مانده'}).json() == []
    for case in (case_a, case_b):
        assert client.get(f"/api/cases/{case['id']}", headers=admin_headers).json()['status'] == 'EXPORTED'
        expenses = client.get(f"/api/cases/{case['id']}/expenses", headers=admin_headers).json()
        assert all(e['bank_account'] is None for e in expenses)

    # Paying the second truck from another account keeps the low account non-negative.
    ok = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [
            {'case_id': case_a['id'], 'bank_account': 'حساب کم‌مانده'},
            {'case_id': case_b['id'], 'bank_account': 'حساب دیگر'},
        ]})
    assert ok.status_code == 200, ok.text
    assert bank_balances(client, accountant) == {'حساب کم‌مانده': 50000, 'حساب دیگر': 350000}


def test_acknowledge_requires_active_known_bank_for_trucks_with_expenses(client, admin_headers):
    category = make_category(client, admin_headers, 'هزینه بانکی ۳')
    make_bank(client, admin_headers, 'حساب غیرفعال', opening=500000, active=False)
    make_bank(client, admin_headers, 'حساب معتبر', opening=500000)
    case = ready_case(client, admin_headers, '50-505ب50', category, 100000)
    empty_case = ready_case(client, admin_headers, '60-606ب60')
    batch_id, _ = export_cases(client, admin_headers, [case, empty_case])
    _, accountant = make_accountant(client, admin_headers)

    missing = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant,
                          json={'notes': 'تأیید'})
    assert missing.status_code == 422 and case['case_number'] in missing.json()['detail']
    unknown = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب ناموجود'}]})
    assert unknown.status_code == 422 and 'تعریف نشده' in unknown.json()['detail']
    inactive = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب غیرفعال'}]})
    assert inactive.status_code == 422 and 'غیرفعال' in inactive.json()['detail']
    foreign = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': 'not-in-batch', 'bank_account': 'حساب معتبر'}]})
    assert foreign.status_code == 422
    assert client.get(f'/api/accounting/batches/{batch_id}', headers=accountant).json()['status'] == 'DELIVERED'
    assert client.get('/api/bank-lines', headers=admin_headers, params={'bank_account': 'حساب معتبر'}).json() == []

    # Only the truck with expenses needs a bank account; the empty truck needs none.
    ok = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب معتبر'}]})
    assert ok.status_code == 200, ok.text
    assert bank_balances(client, accountant)['حساب معتبر'] == 400000
    assert [p['case_id'] for p in ok.json()['payments']] == [case['id']]
    detail = client.get(f'/api/accounting/batches/{batch_id}', headers=accountant).json()
    assert {c['id']: c['bank_account'] for c in detail['cases']} == {
        case['id']: 'حساب معتبر', empty_case['id']: None}
