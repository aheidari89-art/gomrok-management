"""Per-case profit and loss report: filters, margin, Excel and PDF."""
from io import BytesIO
from uuid import uuid4

import openpyxl
from conftest import make_accountant, make_case


def make_owner(client, headers, name):
    response = client.post('/api/owners', headers=headers, json={'name': name})
    assert response.status_code == 201, response.text
    return response.json()


def make_category(client, headers, name, expense_type):
    response = client.post('/api/categories', headers=headers, json={
        'name': name, 'expense_type': expense_type, 'default_amount_rial': 100000, 'amount_editable': True,
        'requires_attachment': False, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_expense(client, headers, case_id, category_id, amount, occurred_at='2026-11-10T10:00:00+03:30'):
    response = client.post('/api/expenses', headers=headers, json={
        'truck_case_id': case_id, 'category_id': category_id, 'amount_rial': amount,
        'occurred_at': occurred_at, 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def add_receipt(client, headers, case_id, amount):
    response = client.post('/api/receipts', headers=headers, json={
        'truck_case_id': case_id, 'amount_rial': amount, 'receipt_type': 'CASH',
        'occurred_at': '2026-11-15T10:00:00+03:30', 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def assign_owner(client, headers, case, owner):
    response = client.patch(f"/api/cases/{case['id']}", headers=headers,
                            json={'cargo_owner_id': owner['id'], 'version': case['version']})
    assert response.status_code == 200, response.text


def seed_profit(client, headers):
    owner_a = make_owner(client, headers, 'صاحب بار سود')
    owner_b = make_owner(client, headers, 'صاحب بار زیان')
    fixed = make_category(client, headers, 'هزینه ثابت سود', 'FIXED')
    variable = make_category(client, headers, 'هزینه متغیر سود', 'VARIABLE')

    profit_case = make_case(client, headers, tractor_plate='71-111الف71', entry_at='2026-11-08T10:00:00+03:30')
    loss_case = make_case(client, headers, tractor_plate='72-222ب72', entry_at='2026-11-20T10:00:00+03:30')
    settled_case = make_case(client, headers, tractor_plate='73-333ج73', entry_at='2026-10-01T10:00:00+03:30')
    assign_owner(client, headers, profit_case, owner_a)
    assign_owner(client, headers, loss_case, owner_b)
    assign_owner(client, headers, settled_case, owner_a)

    add_expense(client, headers, profit_case['id'], fixed['id'], 100000)
    add_expense(client, headers, profit_case['id'], variable['id'], 50000)
    add_receipt(client, headers, profit_case['id'], 200000)  # balance 50000, margin 25%

    add_expense(client, headers, loss_case['id'], fixed['id'], 100000)
    add_receipt(client, headers, loss_case['id'], 50000)  # balance -50000, margin -100%

    add_expense(client, headers, settled_case['id'], variable['id'], 80000)
    add_receipt(client, headers, settled_case['id'], 80000)  # balance 0, margin 0%
    return profit_case, loss_case, settled_case, owner_a, owner_b


def test_case_profit_rows_totals_and_owner_filter(client, admin_headers):
    profit_case, loss_case, settled_case, owner_a, owner_b = seed_profit(client, admin_headers)
    response = client.get('/api/reports/case-profit', headers=admin_headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['range_label'] == 'همه تاریخ‌ها'
    assert [(o['id'], o['name']) for o in data['available_owners']] == [
        (owner_b['id'], 'صاحب بار زیان'), (owner_a['id'], 'صاحب بار سود')]
    assert all(row['id'] != 'none' for row in data['available_owners'])
    assert [c['case_id'] for c in data['cases']] == [settled_case['id'], profit_case['id'], loss_case['id']]
    cases = {c['case_id']: c for c in data['cases']}

    p = cases[profit_case['id']]
    assert (p['fixed_rial'], p['variable_rial'], p['expenses_rial'], p['receipts_rial'], p['balance_rial'],
            p['margin_percent'], p['status'], p['status_label']) == (
        100000, 50000, 150000, 200000, 50000, 25.0, 'PROFIT', 'سودده')
    l = cases[loss_case['id']]
    assert (l['expenses_rial'], l['receipts_rial'], l['balance_rial'], l['margin_percent'],
            l['status'], l['status_label']) == (100000, 50000, -50000, -100.0, 'LOSS', 'زیان‌ده')
    s = cases[settled_case['id']]
    assert (s['balance_rial'], s['margin_percent'], s['status']) == (0, 0.0, 'SETTLED')

    assert data['totals'] == {
        'case_count': 3, 'profit_case_count': 1, 'loss_case_count': 1, 'settled_case_count': 1,
        'fixed_rial': 200000, 'variable_rial': 130000, 'expenses_rial': 330000, 'receipts_rial': 330000,
        'balance_rial': 0, 'margin_percent': 0.0,
    }

    filtered = client.get('/api/reports/case-profit', headers=admin_headers,
                          params={'owner_id': owner_a['id']}).json()
    assert {c['case_id'] for c in filtered['cases']} == {profit_case['id'], settled_case['id']}
    assert filtered['filters'] == {'owner_id': owner_a['id'], 'owner_name': 'صاحب بار سود'}
    assert filtered['totals']['receipts_rial'] == 280000 and filtered['totals']['balance_rial'] == 50000
    assert len(filtered['available_owners']) == 2

    no_owner_case = make_case(client, admin_headers, tractor_plate='74-444د74', entry_at='2026-11-25T10:00:00+03:30')
    assert client.get('/api/reports/case-profit', headers=admin_headers,
                      params={'owner_id': 'none'}).json()['cases'][0]['case_id'] == no_owner_case['id']


def test_case_profit_date_range_excel_pdf_and_roles(client, admin_headers):
    profit_case, loss_case, settled_case, owner_a, _ = seed_profit(client, admin_headers)
    params = {'from_date': '2026-11-01T00:00:00+03:30', 'to_date': '2026-11-30T23:59:59+03:30'}
    november = client.get('/api/reports/case-profit', headers=admin_headers, params=params).json()
    assert {c['case_id'] for c in november['cases']} == {profit_case['id'], loss_case['id']}
    assert november['range_label'] == 'از 1405/08/10 تا 1405/09/09'

    xlsx = client.get('/api/reports/case-profit/export.xlsx', headers=admin_headers, params=params)
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert book.sheetnames == ['Cases']
    rows = list(book['Cases'].iter_rows(values_only=True))
    headers = rows[0]
    assert 'margin_percent' in headers and 'balance_rial' in headers
    assert len(rows) == 4  # header + two cases + totals row
    profit_row = next(dict(zip(headers, row)) for row in rows[1:] if row[headers.index('case_id')] == profit_case['id'])
    assert (profit_row['fixed_rial'], profit_row['variable_rial'], profit_row['balance_rial'],
            profit_row['margin_percent'], profit_row['status_label']) == (100000, 50000, 50000, 25.0, 'سودده')
    totals_row = rows[-1]
    assert totals_row[1] == 'جمع' and totals_row[headers.index('balance_rial')] == 0

    pdf = client.get('/api/reports/case-profit/export.pdf', headers=admin_headers,
                     params={**params, 'owner_id': owner_a['id']})
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
    assert '.pdf' in pdf.headers['content-disposition']

    empty = client.get('/api/reports/case-profit/export.xlsx', headers=admin_headers,
                       params={'from_date': '2027-01-01T00:00:00+03:30', 'to_date': '2027-01-31T23:59:59+03:30'})
    assert empty.status_code == 200 and openpyxl.load_workbook(BytesIO(empty.content))['Cases'].max_row == 2
    empty_pdf = client.get('/api/reports/case-profit/export.pdf', headers=admin_headers,
                           params={'from_date': '2027-01-01T00:00:00+03:30'})
    assert empty_pdf.status_code == 200 and empty_pdf.content.startswith(b'%PDF-')

    # Accounting sees only cases that reached accounting status; these are OPEN.
    _, accountant = make_accountant(client, admin_headers)
    assert client.get('/api/reports/case-profit', headers=accountant).json()['cases'] == []

    # A recorder sees only their own cases.
    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-profit', 'password': 'Recorder-Password-123!', 'full_name': 'ثبت‌کننده سود',
        'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={'username': 'recorder-profit', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    own_case = make_case(client, recorder, tractor_plate='75-555ه75', entry_at='2026-11-12T10:00:00+03:30')
    category = make_category(client, admin_headers, 'هزینه ثابت ثبت‌کننده', 'FIXED')
    add_expense(client, recorder, own_case['id'], category['id'], 40000)
    recorder_data = client.get('/api/reports/case-profit', headers=recorder).json()
    assert [c['case_id'] for c in recorder_data['cases']] == [own_case['id']]
    assert recorder_data['totals']['balance_rial'] == -40000


def test_case_profit_shows_case_followup_in_table_and_exports(client, admin_headers):
    profit_case, loss_case, _, owner_a, _ = seed_profit(client, admin_headers)
    before = client.get('/api/reports/case-profit', headers=admin_headers).json()
    assert before['followup_statuses'][0] == {'key': 'NEW', 'label': 'در انتظار پیگیری'}
    row = next(c for c in before['cases'] if c['case_id'] == profit_case['id'])
    assert (row['followup_status'], row['followup_label'], row['promise_date_jalali'], row['reminder']) == (
        'NEW', 'در انتظار پیگیری', None, None)

    saved = client.put(f"/api/reports/receivables-aging/follow-up/{profit_case['id']}", headers=admin_headers, json={
        'status': 'PROMISED', 'promise_date_jalali': '۱۴۰۵/۱۰/۱۲', 'reminder': 'تماس هفته بعد'})
    assert saved.status_code == 200, saved.text

    report = client.get('/api/reports/case-profit', headers=admin_headers,
                         params={'owner_id': owner_a['id']}).json()
    row = next(c for c in report['cases'] if c['case_id'] == profit_case['id'])
    assert (row['followup_status'], row['followup_label'], row['promise_date_jalali'], row['reminder']) == (
        'PROMISED', 'قول پرداخت', '1405/10/12', 'تماس هفته بعد')
    assert row['margin_percent'] == 25.0 and row['balance_rial'] == 50000

    xlsx = client.get('/api/reports/case-profit/export.xlsx', headers=admin_headers)
    assert xlsx.status_code == 200
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    rows = list(book['Cases'].iter_rows(values_only=True))
    headers = rows[0]
    saved_row = next(dict(zip(headers, r)) for r in rows[1:] if r[headers.index('case_id')] == profit_case['id'])
    assert (saved_row['followup_status'], saved_row['followup_label'], saved_row['promise_date_jalali'],
            saved_row['reminder']) == ('PROMISED', 'قول پرداخت', '1405/10/12', 'تماس هفته بعد')
    loss_row = next(dict(zip(headers, r)) for r in rows[1:] if r[headers.index('case_id')] == loss_case['id'])
    assert loss_row['followup_status'] == 'NEW' and loss_row['followup_label'] == 'در انتظار پیگیری'

    pdf = client.get('/api/reports/case-profit/export.pdf', headers=admin_headers)
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
