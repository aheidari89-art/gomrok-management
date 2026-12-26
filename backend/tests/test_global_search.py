"""Global search across cases, expenses, receipts, bank lines and bank accounts, plus saved filters."""
from uuid import uuid4

from conftest import make_case


def make_owner(client, headers, name='صاحب بار جست‌وجو'):
    response = client.post('/api/owners', headers=headers, json={'name': name})
    assert response.status_code == 201, response.text
    return response.json()


def make_category(client, headers, name='هزینه جست‌وجو'):
    response = client.post('/api/categories', headers=headers, json={
        'name': name, 'expense_type': 'FIXED', 'default_amount_rial': 100000, 'amount_editable': True,
        'requires_attachment': False, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_expense(client, headers, case_id, category_id, amount, occurred_at, description, account):
    response = client.post('/api/expenses', headers=headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'category_id': category_id,
        'amount_rial': amount, 'occurred_at': occurred_at, 'description': description,
        'bank_account': account})
    assert response.status_code == 201, response.text
    return response.json()


def add_receipt(client, headers, case_id, amount, occurred_at, description, account):
    response = client.post('/api/receipts', headers=headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'amount_rial': amount,
        'receipt_type': 'CASH', 'occurred_at': occurred_at, 'description': description,
        'bank_account': account})
    assert response.status_code == 201, response.text
    return response.json()


def seed_search_data(client, headers):
    owner = make_owner(client, headers)
    account_title = 'حساب جست‌وجو'
    bank = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک جست‌وجو', 'account_title': account_title,
        'account_number': '123456789', 'opening_balance_rial': 0, 'is_active': True})
    assert bank.status_code == 201, bank.text
    category = make_category(client, headers)
    case = make_case(client, headers, tractor_plate='77-777ز77', entry_at='2026-11-10T10:00:00+03:30',
                     declaration_number='DEC-SEARCH-77')
    patched = client.patch(f"/api/cases/{case['id']}", headers=headers,
                           json={'cargo_owner_id': owner['id'], 'version': case['version']})
    assert patched.status_code == 200, patched.text
    expense = add_expense(client, headers, case['id'], category['id'], 250000,
                          '2026-11-11T10:00:00+03:30', 'هزینه جست‌وجو', account_title)
    receipt = add_receipt(client, headers, case['id'], 125000,
                          '2026-11-12T10:00:00+03:30', 'واریز جست‌وجو', account_title)
    line = client.post('/api/bank-lines', headers=headers, json={
        'bank_account': account_title, 'occurred_at': '2026-11-13T10:00:00+03:30',
        'credit_rial': 900000, 'description': 'تراکنش جست‌وجو', 'reference': 'REF-77',
        'title': 'واریز مشتری'})
    assert line.status_code == 201, line.text
    return {'owner': owner, 'category': category, 'case': patched.json(), 'expense': expense,
            'receipt': receipt, 'line': line.json(), 'account_title': account_title}


def test_global_search_text_digits_and_section_filter(client, admin_headers):
    data = seed_search_data(client, admin_headers)
    response = client.get('/api/search', headers=admin_headers, params={'q': 'جست‌وجو'})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['total_count'] == 5 and not result['truncated']
    assert result['counts'] == {'CASE': 1, 'EXPENSE': 1, 'RECEIPT': 1, 'BANK_LINE': 1, 'BANK_ACCOUNT': 1}
    assert {item['kind'] for item in result['results']} == {'CASE', 'EXPENSE', 'RECEIPT', 'BANK_LINE', 'BANK_ACCOUNT'}
    by_kind = {item['kind']: item for item in result['results']}
    assert by_kind['CASE']['id'] == data['case']['id']
    assert by_kind['CASE']['reference'] == 'DEC-SEARCH-77'
    assert by_kind['EXPENSE']['id'] == data['expense']['id']
    assert by_kind['EXPENSE']['amount_rial'] == 250000
    assert by_kind['EXPENSE']['title'] == 'هزینه جست‌وجو'
    assert by_kind['RECEIPT']['id'] == data['receipt']['id']
    assert by_kind['RECEIPT']['title'] == 'واریزی نقدی' and by_kind['RECEIPT']['status_label'] == 'نقدی'
    assert by_kind['BANK_LINE']['id'] == data['line']['id']
    assert by_kind['BANK_LINE']['reference'] == 'REF-77'
    assert by_kind['BANK_ACCOUNT']['account'] == data['account_title']
    assert (by_kind['CASE']['date_jalali'], by_kind['CASE']['time']) == ('1405/08/19', '10:00')
    assert (by_kind['EXPENSE']['date_jalali'], by_kind['EXPENSE']['time']) == ('1405/08/20', '10:00')
    assert (by_kind['RECEIPT']['date_jalali'], by_kind['RECEIPT']['time']) == ('1405/08/21', '10:00')
    assert result['available_accounts'] == [data['account_title']]
    assert result['available_owners'] == ['صاحب بار جست‌وجو']
    assert [scope['key'] for scope in result['scopes']] == ['all', 'cases', 'expenses', 'receipts', 'bank-lines', 'bank-accounts']

    # Persian digits normalize: the plate 77-777ز77 matches the query ۷۷۷.
    digits = client.get('/api/search', headers=admin_headers, params={'q': '۷۷۷', 'scope': 'cases'}).json()
    assert digits['counts']['CASE'] == 1 and digits['results'][0]['id'] == data['case']['id']
    assert digits['counts']['EXPENSE'] == 0 and digits['counts']['BANK_ACCOUNT'] == 0

    only_receipts = client.get('/api/search', headers=admin_headers, params={'scope': 'receipts'}).json()
    assert {item['kind'] for item in only_receipts['results']} == {'RECEIPT'}
    assert only_receipts['counts'] == {'CASE': 0, 'EXPENSE': 0, 'RECEIPT': 1, 'BANK_LINE': 0, 'BANK_ACCOUNT': 0}
    assert only_receipts['results'][0]['snippet'] == 'توضیح: واریز جست‌وجو'

    by_type = client.get('/api/search', headers=admin_headers, params={'q': 'نقدی'}).json()
    assert [(item['kind'], item['id'], item['snippet']) for item in by_type['results']] == [
        ('RECEIPT', data['receipt']['id'], 'نوع واریزی: نقدی')]

    case_only = client.get('/api/search', headers=admin_headers, params={'q': 'DEC-SEARCH-77'}).json()
    assert [item['kind'] for item in case_only['results']] == ['CASE']

    empty = client.get('/api/search', headers=admin_headers, params={'q': 'عبارت-ناموجود'}).json()
    assert empty['total_count'] == 0 and empty['results'] == []


def test_global_search_keeps_local_wall_time_across_midnight(client, admin_headers):
    data = seed_search_data(client, admin_headers)
    late = add_receipt(client, admin_headers, data['case']['id'], 10000,
                       '2026-11-12T23:45:00+03:30', 'واریز شبانه', None)
    results = client.get('/api/search', headers=admin_headers, params={'q': 'شبانه'}).json()['results']
    assert [(item['kind'], item['id'], item['date_jalali'], item['time']) for item in results] == [
        ('RECEIPT', late['id'], '1405/08/21', '23:45')]


def test_global_search_advanced_filters(client, admin_headers):
    data = seed_search_data(client, admin_headers)
    case = data['case']

    by_case_number = client.get('/api/search', headers=admin_headers,
                                params={'case_number': case['case_number']}).json()
    assert [item['kind'] for item in by_case_number['results']] == ['CASE', 'EXPENSE', 'RECEIPT']

    by_plate = client.get('/api/search', headers=admin_headers, params={'plate': '777'}).json()
    assert [item['kind'] for item in by_plate['results']] == ['CASE', 'EXPENSE', 'RECEIPT']

    by_owner = client.get('/api/search', headers=admin_headers, params={'owner': 'صاحب بار جست‌وجو'}).json()
    assert [item['kind'] for item in by_owner['results']] == ['CASE', 'EXPENSE', 'RECEIPT']

    by_account = client.get('/api/search', headers=admin_headers, params={'account': 'حساب جست‌وجو'}).json()
    assert [item['kind'] for item in by_account['results']] == ['EXPENSE', 'RECEIPT', 'BANK_LINE', 'BANK_ACCOUNT']

    # 2026-11-11 and 2026-11-12 are 1405/08/20 and 1405/08/21.
    by_date = client.get('/api/search', headers=admin_headers,
                         params={'date_from': '1405/08/20', 'date_to': '۱۴۰۵/۰۸/۲۱'}).json()
    assert [item['kind'] for item in by_date['results']] == ['EXPENSE', 'RECEIPT']
    assert by_date['filters']['date_from'] == '1405/08/20' and by_date['filters']['date_to'] == '1405/08/21'

    by_amount = client.get('/api/search', headers=admin_headers,
                           params={'amount_min': 200000, 'amount_max': 300000}).json()
    assert [item['kind'] for item in by_amount['results']] == ['EXPENSE']

    line_amount = client.get('/api/search', headers=admin_headers,
                             params={'amount_min': 800000, 'amount_max': 1000000}).json()
    assert [item['kind'] for item in line_amount['results']] == ['BANK_LINE']

    combined = client.get('/api/search', headers=admin_headers, params={
        'owner': 'جست‌وجو', 'account': data['account_title'], 'date_from': '1405/08/20',
        'date_to': '1405/08/21', 'amount_max': 200000}).json()
    assert [item['kind'] for item in combined['results']] == ['RECEIPT']
    assert combined['total_count'] == 1 and combined['filters']['q'] == ''


def test_global_search_validation_errors(client, admin_headers):
    for params in (
        {'scope': 'unknown'},
        {'date_from': '1405/13/40'},
        {'date_to': 'not-a-date'},
        {'date_from': '1405/09/10', 'date_to': '1405/09/01'},
        {'amount_min': 500, 'amount_max': 100},
        {'amount_min': -1},
    ):
        response = client.get('/api/search', headers=admin_headers, params=params)
        assert response.status_code == 422, (params, response.text)
    assert client.get('/api/search').status_code == 401


def test_global_search_role_visibility(client, admin_headers):
    data = seed_search_data(client, admin_headers)
    created = client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-search', 'password': 'Recorder-Password-123!',
        'full_name': 'ثبت‌کننده جست‌وجو', 'role': 'RECORDER'})
    assert created.status_code == 201, created.text
    token = client.post('/api/auth/login', json={
        'username': 'recorder-search', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}

    # Admin data is not visible to the recorder.
    hidden = client.get('/api/search', headers=recorder, params={'q': data['case']['case_number']}).json()
    assert hidden['counts']['CASE'] == hidden['counts']['EXPENSE'] == hidden['counts']['RECEIPT'] == 0
    hidden_all = client.get('/api/search', headers=recorder).json()
    assert hidden_all['counts']['CASE'] == hidden_all['counts']['EXPENSE'] == hidden_all['counts']['RECEIPT'] == 0

    owner = make_owner(client, recorder, 'صاحب بار ثبت‌کننده')
    case = make_case(client, recorder, tractor_plate='99-999ق99', entry_at='2026-11-20T10:00:00+03:30')
    patched = client.patch(f"/api/cases/{case['id']}", headers=recorder,
                           json={'cargo_owner_id': owner['id'], 'version': case['version']})
    assert patched.status_code == 200, patched.text
    category = make_category(client, admin_headers, 'هزینه جست‌وجو ثبت‌کننده')
    add_expense(client, recorder, case['id'], category['id'], 450000,
                '2026-11-21T10:00:00+03:30', 'هزینه ثبت‌کننده', None)
    own = client.get('/api/search', headers=recorder, params={'q': 'ثبت‌کننده'}).json()
    assert own['counts']['CASE'] == own['counts']['EXPENSE'] == 1
    assert {item['id'] for item in own['results'] if item['kind'] in {'CASE', 'EXPENSE'}} == {case['id'], own['results'][1]['id']}
    assert own['available_owners'] == ['صاحب بار ثبت‌کننده']

    # Accounting sees neither the open admin case nor the recorder's open case.
    _, accountant = __import__('conftest').make_accountant(client, admin_headers)
    accounting = client.get('/api/search', headers=accountant, params={'q': data['owner']['name']}).json()
    assert accounting['counts']['CASE'] == accounting['counts']['EXPENSE'] == accounting['counts']['RECEIPT'] == 0


def test_saved_search_filters_round_trip_and_isolation(client, admin_headers):
    assert client.get('/api/search/saved-filters', headers=admin_headers).json() == []
    payload = {'name': '  فیلتر آبان  ', 'filters': {
        'q': ' ۷۷۷ ', 'scope': 'cases', 'plate': '77-777', 'owner': 'جست‌وجو',
        'date_from': '۱۴۰۵/۰۸/۰۱', 'date_to': '1405-08-30', 'amount_min': 1000, 'amount_max': 2000}}
    saved = client.post('/api/search/saved-filters', headers=admin_headers, json=payload)
    assert saved.status_code == 200, saved.text
    item = saved.json()
    assert item['name'] == 'فیلتر آبان'
    assert item['filters'] == {
        'q': '۷۷۷', 'scope': 'cases', 'case_number': '', 'plate': '77-777', 'owner': 'جست‌وجو',
        'account': '', 'date_from': '1405/08/01', 'date_to': '1405/08/30',
        'amount_min': 1000, 'amount_max': 2000}
    listed = client.get('/api/search/saved-filters', headers=admin_headers).json()
    assert [(row['id'], row['name']) for row in listed] == [(item['id'], 'فیلتر آبان')]

    updated = client.post('/api/search/saved-filters', headers=admin_headers, json={
        'name': 'فیلتر آبان', 'filters': {'q': 'واریز', 'scope': 'receipts'}})
    assert updated.status_code == 200
    updated_item = updated.json()
    assert updated_item['id'] == item['id'] and updated_item['filters']['q'] == 'واریز'
    assert updated_item['filters']['scope'] == 'receipts'
    assert len(client.get('/api/search/saved-filters', headers=admin_headers).json()) == 1

    for bad in ({'name': '   ', 'filters': {}}, {'name': 'بد', 'filters': {'scope': 'nope'}},
                {'name': 'بد', 'filters': {'date_from': '1405/13/01'}},
                {'name': 'بد', 'filters': {'amount_min': 20, 'amount_max': 10}}):
        response = client.post('/api/search/saved-filters', headers=admin_headers, json=bad)
        assert response.status_code == 422, (bad, response.text)

    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-saved', 'password': 'Recorder-Password-123!',
        'full_name': 'ثبت‌کننده فیلتر', 'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={
        'username': 'recorder-saved', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    assert client.get('/api/search/saved-filters', headers=recorder).json() == []
    assert client.delete(f"/api/search/saved-filters/{item['id']}", headers=recorder).status_code == 404
    assert client.delete('/api/search/saved-filters/unknown', headers=admin_headers).status_code == 404

    # Saving the same name for another user creates an independent filter.
    other = client.post('/api/search/saved-filters', headers=recorder, json={
        'name': 'فیلتر آبان', 'filters': {'q': 'خودم'}}).json()
    assert other['id'] != item['id'] and other['filters']['q'] == 'خودم'

    deleted = client.delete(f"/api/search/saved-filters/{item['id']}", headers=admin_headers)
    assert deleted.status_code == 200 and deleted.json()['deleted'] is True
    assert client.get('/api/search/saved-filters', headers=admin_headers).json() == []
    assert [row['id'] for row in client.get('/api/search/saved-filters', headers=recorder).json()] == [other['id']]
