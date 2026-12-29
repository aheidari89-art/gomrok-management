"""Report dates/times must keep SQLite local wall time and filter by local day."""
from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

import openpyxl
from conftest import make_accountant, make_case
from test_accounting_bank_payment import export_cases, make_bank as bank_for_payment
from test_accounting_bank_payment import make_category as category_for_payment, ready_case

CATEGORY = 'هزینه زمان گزارش'
ACCOUNT = 'حساب زمان گزارش'


def make_category(client, headers):
    response = client.post('/api/categories', headers=headers, json={
        'name': CATEGORY, 'expense_type': 'FIXED', 'default_amount_rial': 100000, 'amount_editable': True,
        'requires_attachment': False, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_expense(client, headers, case_id, category_id, amount, occurred_at):
    response = client.post('/api/expenses', headers=headers, json={
        'truck_case_id': case_id, 'category_id': category_id, 'amount_rial': amount,
        'occurred_at': occurred_at, 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def make_bank(client, headers):
    response = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک زمان گزارش', 'account_title': ACCOUNT,
        'account_number': '999888777', 'opening_balance_rial': 0, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_line(client, headers, occurred_at, debit=0, credit=0, description=''):
    response = client.post('/api/bank-lines', headers=headers, json={
        'bank_account': ACCOUNT, 'occurred_at': occurred_at, 'debit_rial': debit, 'credit_rial': credit,
        'description': description})
    assert response.status_code == 201, response.text
    return response.json()


def test_case_reports_keep_local_wall_time_and_filter_local_day(client, admin_headers):
    category = make_category(client, admin_headers)
    earlier_case = make_case(client, admin_headers, tractor_plate='61-101الف61', entry_at='2026-11-09T23:50:00+03:30')
    late_case = make_case(client, admin_headers, tractor_plate='61-111الف61', entry_at='2026-11-10T23:45:00+03:30',
                          declaration_number='DEC-TIME-1')
    next_case = make_case(client, admin_headers, tractor_plate='61-121الف61', entry_at='2026-11-11T00:15:00+03:30')
    add_expense(client, admin_headers, late_case['id'], category['id'], 100000, '2026-11-10T23:50:00+03:30')

    rows = client.get('/api/reports/cases', headers=admin_headers, params={'case_ids': late_case['id']}).json()
    assert [(row['date_jalali'], row['time']) for row in rows] == [('1405/08/19', '23:45')]
    assert [(e['date_jalali'], e['time']) for e in rows[0]['expenses']] == [('1405/08/19', '23:50')]

    xlsx = client.get('/api/reports/export.xlsx', headers=admin_headers,
                      params={'report_type': 'cases', 'case_ids': late_case['id']})
    assert xlsx.status_code == 200, xlsx.text
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    truck_rows = list(book['Trucks'].iter_rows(values_only=True))
    truck = dict(zip(truck_rows[0], truck_rows[1]))
    assert (truck['entry_date_jalali'], truck['entry_time']) == ('1405/08/19', '23:45')
    expense_rows = list(book['Expenses'].iter_rows(values_only=True))
    expense = dict(zip(expense_rows[0], expense_rows[1]))
    assert (expense['date_jalali'], expense['time']) == ('1405/08/19', '23:50')

    profit = client.get('/api/reports/case-profit', headers=admin_headers).json()
    profit_case = next(c for c in profit['cases'] if c['case_id'] == late_case['id'])
    assert profit_case['entry_date_jalali'] == '1405/08/19'

    aging = client.get('/api/reports/receivables-aging', headers=admin_headers,
                       params={'as_of': '2026-11-11T12:00:00+03:30'}).json()
    aging_case = next(c for c in aging['cases'] if c['case_id'] == late_case['id'])
    assert (aging_case['entry_date_jalali'], aging_case['age_days']) == ('1405/08/19', 1)

    # UTC bounds from the browser for the local day 1405/08/19 (2026-11-10) include only that day.
    filtered = client.get('/api/reports/cases', headers=admin_headers, params={
        'from_date': '2026-11-09T20:30:00.000Z', 'to_date': '2026-11-10T20:29:59.999Z'}).json()
    assert [row['id'] for row in filtered] == [late_case['id']]
    assert {earlier_case['id'], next_case['id']}.isdisjoint({row['id'] for row in filtered})


def test_bank_reports_keep_local_wall_time_and_filter_local_day(client, admin_headers):
    make_bank(client, admin_headers)
    early_line = add_line(client, admin_headers, '2026-11-11T23:30:00+03:30', credit=5000, description='شب قبل')
    credit_line = add_line(client, admin_headers, '2026-11-12T23:55:00+03:30', credit=100000, description='واریز شبانه')
    debit_line = add_line(client, admin_headers, '2026-11-12T23:58:00+03:30', debit=50000, description='پرداخت شبانه')

    report = client.get('/api/reports/bank-accounts', headers=admin_headers,
                        params={'bank_account': ACCOUNT}).json()
    lines = {line['id']: line for line in report['lines']}
    assert (lines[credit_line['id']]['date_jalali'], lines[credit_line['id']]['time']) == ('1405/08/21', '23:55')
    assert (lines[debit_line['id']]['date_jalali'], lines[debit_line['id']]['time']) == ('1405/08/21', '23:58')

    reconciliation = client.get('/api/reports/bank-reconciliation', headers=admin_headers,
                                params={'bank_account': ACCOUNT}).json()
    reconciled = next(line for line in reconciliation['lines'] if line['id'] == debit_line['id'])
    assert (reconciled['date_jalali'], reconciled['time']) == ('1405/08/21', '23:58')

    xlsx = client.get('/api/reports/bank-accounts/export.xlsx', headers=admin_headers,
                      params={'bank_account': ACCOUNT})
    assert xlsx.status_code == 200, xlsx.text
    sheet_rows = list(openpyxl.load_workbook(BytesIO(xlsx.content))['BankLines'].iter_rows(values_only=True))
    sheet_line = next(dict(zip(sheet_rows[0], row)) for row in sheet_rows[1:] if row[2] == '1405/08/21')
    assert (sheet_line['date_jalali'], sheet_line['time']) == ('1405/08/21', '23:55')
    assert 'شب قبل' not in {row[4] for row in sheet_rows[1:]}

    filtered = client.get('/api/reports/bank-accounts', headers=admin_headers, params={
        'bank_account': ACCOUNT,
        'from_date': '2026-11-11T20:30:00.000Z', 'to_date': '2026-11-12T20:29:59.999Z'}).json()
    assert {line['id'] for line in filtered['lines']} == {credit_line['id'], debit_line['id']}
    assert early_line['id'] not in {line['id'] for line in filtered['lines']}


def test_dashboard_keeps_boundary_wall_time_in_month_and_trend(client, admin_headers):
    category = make_category(client, admin_headers)
    azar_case = make_case(client, admin_headers, tractor_plate='62-222ب62', entry_at='2026-12-05T10:00:00+03:30')
    dey_case = make_case(client, admin_headers, tractor_plate='63-333ج63', entry_at='2026-12-23T10:00:00+03:30')
    # Last day of Azar 1405 (2026-12-21) late night; last day of Dey 1405 (2027-01-20) late night.
    add_expense(client, admin_headers, azar_case['id'], category['id'], 70000, '2026-12-21T23:45:00+03:30')
    add_expense(client, admin_headers, dey_case['id'], category['id'], 80000, '2027-01-20T23:45:00+03:30')

    data = client.get('/api/reports/dashboard', headers=admin_headers,
                      params={'anchor': '2026-12-25T12:00:00+03:30'}).json()
    assert data['cards']['case_count'] == {'value': 1, 'previous': 1, 'delta_percent': 0.0}
    assert data['cards']['expenses_rial']['value'] == 80000
    assert data['cards']['expenses_rial']['previous'] == 70000
    trend = {month['key']: month for month in data['trend']}
    assert trend['1405/09']['expenses_rial'] == 70000
    assert trend['1405/10']['expenses_rial'] == 80000


def test_accounting_acknowledgement_bank_line_keeps_local_wall_time(client, admin_headers, monkeypatch):
    import app.api.router as router_module

    title = 'حساب زمان تأیید بسته'
    category = category_for_payment(client, admin_headers, 'هزینه زمان تأیید بسته')
    bank_for_payment(client, admin_headers, title, opening=500000)
    case = ready_case(client, admin_headers, '71-717ب71', category, 125000)
    batch_id, batch_number = export_cases(client, admin_headers, [case])
    _, accountant = make_accountant(client, admin_headers)

    # Local time is 2026-11-13 00:15 (1405/08/22), while UTC is still 2026-11-12 20:45.
    fixed_now = datetime(2026, 11, 12, 20, 45, tzinfo=timezone.utc)
    monkeypatch.setattr(router_module, 'utcnow', lambda: fixed_now)
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': title}]})
    assert ack.status_code == 200, ack.text

    payment = next(line for line in client.get('/api/bank-lines', headers=accountant).json() if line['trailer_payment'])
    assert payment['reference'] == batch_number
    assert payment['occurred_at'].startswith('2026-11-13T00:15')

    report = client.get('/api/reports/bank-accounts', headers=accountant, params={'bank_account': title}).json()
    assert [(line['date_jalali'], line['time']) for line in report['lines']] == [('1405/08/22', '00:15')]

    # Browser sends UTC bounds for the local day 1405/08/22; the line belongs only to that day.
    day = client.get('/api/reports/bank-accounts', headers=accountant, params={
        'bank_account': title, 'from_date': '2026-11-12T20:30:00.000Z', 'to_date': '2026-11-13T20:29:59.999Z'}).json()
    assert [line['id'] for line in day['lines']] == [payment['id']]
    previous_day = client.get('/api/reports/bank-accounts', headers=accountant, params={
        'bank_account': title, 'from_date': '2026-11-11T20:30:00.000Z', 'to_date': '2026-11-12T20:29:59.999Z'}).json()
    assert previous_day['lines'] == [] and previous_day['expense_items'] == []
