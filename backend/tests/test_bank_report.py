"""Bank account report for the accountant: real balances, date-range lines, Excel and PDF."""
from io import BytesIO

import openpyxl
from conftest import make_accountant


def make_bank(client, headers, title, opening):
    r = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک گزارش', 'account_title': title, 'account_number': '123456789',
        'opening_balance_rial': opening, 'is_active': True})
    assert r.status_code == 201, r.text
    return r.json()


def add_line(client, headers, account, occurred_at, debit=0, credit=0, title='', reference=None):
    r = client.post('/api/bank-lines', headers=headers, json={
        'bank_account': account, 'occurred_at': occurred_at, 'debit_rial': debit, 'credit_rial': credit,
        'title': title, 'reference': reference})
    assert r.status_code == 201, r.text
    return r.json()


def make_recorder(client, admin_headers, username='recorder-bank-report'):
    r = client.post('/api/users', headers=admin_headers, json={
        'username': username, 'password': 'Recorder-Password-123!', 'full_name': 'ثبت‌کننده گزارش بانک', 'role': 'RECORDER'})
    assert r.status_code == 201, r.text
    token = client.post('/api/auth/login', json={'username': username, 'password': 'Recorder-Password-123!'}).json()['access_token']
    return {'Authorization': f'Bearer {token}'}


def seed_report_data(client, admin_headers):
    make_bank(client, admin_headers, 'حساب گزارش الف', 500000)
    make_bank(client, admin_headers, 'حساب گزارش ب', 200000)
    add_line(client, admin_headers, 'حساب گزارش الف', '2026-11-05T09:00:00+03:30', credit=100000,
             title='واریز مشتری', reference='REF-1')
    add_line(client, admin_headers, 'حساب گزارش الف', '2026-11-10T10:00:00+03:30', debit=50000,
             title='پرداخت هزینه', reference='REF-2')
    add_line(client, admin_headers, 'حساب گزارش الف', '2026-12-02T11:00:00+03:30', debit=20000,
             title='پرداخت آذر', reference='REF-4')
    add_line(client, admin_headers, 'حساب گزارش ب', '2026-10-01T08:00:00+03:30', credit=80000, title='واریز مهر')
    add_line(client, admin_headers, 'حساب گزارش ب', '2026-11-15T12:00:00+03:30', debit=30000,
             title='پرداخت دوم', reference='REF-3')


RANGE = {'from_date': '2026-11-01T00:00:00+03:30', 'to_date': '2026-11-30T23:59:59+03:30'}


def test_accountant_bank_report_balances_lines_and_account_filter(client, admin_headers):
    seed_report_data(client, admin_headers)
    _, accountant = make_accountant(client, admin_headers)

    report = client.get('/api/reports/bank-accounts', headers=accountant, params=RANGE)
    assert report.status_code == 200, report.text
    data = report.json()
    accounts = {a['account_title']: a for a in data['accounts']}
    assert set(accounts) == {'حساب گزارش الف', 'حساب گزارش ب'}
    assert {a['account_title'] for a in data['available_accounts']} == set(accounts)
    assert (accounts['حساب گزارش الف']['opening_balance_rial'], accounts['حساب گزارش الف']['period_credit_rial'],
            accounts['حساب گزارش الف']['period_debit_rial'], accounts['حساب گزارش الف']['closing_balance_rial'],
            accounts['حساب گزارش الف']['balance_rial']) == (500000, 100000, 50000, 550000, 530000)
    assert (accounts['حساب گزارش ب']['opening_balance_rial'], accounts['حساب گزارش ب']['period_credit_rial'],
            accounts['حساب گزارش ب']['period_debit_rial'], accounts['حساب گزارش ب']['closing_balance_rial'],
            accounts['حساب گزارش ب']['balance_rial']) == (200000, 0, 30000, 250000, 250000)
    assert data['totals'] == {'opening_balance_rial': 700000, 'period_credit_rial': 100000,
                              'period_debit_rial': 80000, 'closing_balance_rial': 800000, 'balance_rial': 780000}

    assert [(line['bank_account'], line['debit_rial'], line['credit_rial'], line['balance_after_rial'])
            for line in data['lines']] == [
        ('حساب گزارش الف', 0, 100000, 600000),
        ('حساب گزارش الف', 50000, 0, 550000),
        ('حساب گزارش ب', 30000, 0, 250000),
    ]
    assert data['lines'][0]['date_jalali'] and data['lines'][0]['time']
    assert data['lines'][0]['created_by_name']

    filtered = client.get('/api/reports/bank-accounts', headers=accountant,
                          params={**RANGE, 'bank_account': 'حساب گزارش الف'})
    assert filtered.status_code == 200
    only_a = filtered.json()
    assert [a['account_title'] for a in only_a['accounts']] == ['حساب گزارش الف']
    assert len(only_a['available_accounts']) == 2
    assert [line['bank_account'] for line in only_a['lines']] == ['حساب گزارش الف', 'حساب گزارش الف']
    assert only_a['totals']['balance_rial'] == 530000

    # Recorders cannot read the bank report.
    recorder = make_recorder(client, admin_headers)
    assert client.get('/api/reports/bank-accounts', headers=recorder).status_code == 403
    assert client.get('/api/reports/bank-accounts/export.xlsx', headers=recorder).status_code == 403
    assert client.get('/api/reports/bank-accounts/export.pdf', headers=recorder).status_code == 403


def test_bank_report_excel_and_pdf_respect_filters(client, admin_headers):
    seed_report_data(client, admin_headers)
    _, accountant = make_accountant(client, admin_headers)

    xlsx = client.get('/api/reports/bank-accounts/export.xlsx', headers=accountant,
                      params={**RANGE, 'bank_account': 'حساب گزارش الف'})
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    workbook = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ['Accounts', 'BankLines', 'Expenses']
    accounts_sheet = workbook['Accounts']
    headers = [cell.value for cell in accounts_sheet[1]]
    rows = list(accounts_sheet.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 1
    row = dict(zip(headers, rows[0]))
    assert row['account_title'] == 'حساب گزارش الف'
    assert (row['opening_balance_rial'], row['period_credit_rial'], row['period_debit_rial'],
            row['closing_balance_rial'], row['balance_rial']) == (500000, 100000, 50000, 550000, 530000)
    lines_sheet = workbook['BankLines']
    line_headers = [cell.value for cell in lines_sheet[1]]
    line_rows = list(lines_sheet.iter_rows(min_row=2, values_only=True))
    assert len(line_rows) == 2
    line = dict(zip(line_headers, line_rows[1]))
    assert line['bank_account'] == 'حساب گزارش الف' and line['debit_rial'] == 50000
    assert line['balance_after_rial'] == 550000

    pdf = client.get('/api/reports/bank-accounts/export.pdf', headers=accountant, params=RANGE)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers['content-type'].startswith('application/pdf')
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
    assert len(pdf.content) > 5000
    assert '.pdf' in pdf.headers['content-disposition']

    # A range with accounts but no lines still gives valid Excel and PDF output.
    empty = {'from_date': '2027-01-01T00:00:00+03:30', 'to_date': '2027-01-31T23:59:59+03:30'}
    empty_report = client.get('/api/reports/bank-accounts', headers=accountant, params=empty).json()
    assert empty_report['lines'] == [] and len(empty_report['accounts']) == 2
    assert empty_report['accounts'][0]['period_credit_rial'] == 0
    empty_pdf = client.get('/api/reports/bank-accounts/export.pdf', headers=accountant, params=empty)
    assert empty_pdf.status_code == 200 and empty_pdf.content.startswith(b'%PDF-')

    unknown = {'bank_account': 'حساب ناموجود'}
    empty_json = client.get('/api/reports/bank-accounts', headers=accountant, params=unknown)
    assert empty_json.status_code == 200 and empty_json.json()['accounts'] == [] and empty_json.json()['lines'] == []
    assert client.get('/api/reports/bank-accounts/export.pdf', headers=accountant, params=unknown).status_code == 404
    empty_xlsx = client.get('/api/reports/bank-accounts/export.xlsx', headers=accountant, params=unknown)
    assert empty_xlsx.status_code == 200
    empty_book = openpyxl.load_workbook(BytesIO(empty_xlsx.content))
    assert empty_book['Accounts'].max_row == 1 and empty_book['BankLines'].max_row == 1
    assert empty_book['Expenses'].max_row == 1


def test_bank_report_shows_truck_plate_owner_and_expense_details(client, admin_headers):
    from test_accounting_bank_payment import add_expense, export_cases, make_bank, make_category, ready_case

    owner = client.post('/api/owners', headers=admin_headers, json={'name': 'صاحب تریلی گزارش'}).json()
    category = make_category(client, admin_headers, 'هزینه گزارش تریلی')
    make_bank(client, admin_headers, 'حساب پرداخت جزئیات', opening=900000)
    case = client.post('/api/cases', headers=admin_headers, json={
        'tractor_plate': '77-707ج77', 'entry_at': '2026-11-08T10:00:00+03:30', 'cargo_owner_id': owner['id']}).json()
    assert client.patch(f"/api/cases/{case['id']}", headers=admin_headers, json={
        'cargo_owner_id': owner['id'], 'version': case['version']}).status_code == 200
    add_expense(client, admin_headers, case['id'], category, 120000)
    for version, target in ((2, 'IN_PROGRESS'), (3, 'READY_FOR_ACCOUNTING')):
        body = {'version': version, 'target': target}
        if target == 'READY_FOR_ACCOUNTING': body['no_pending_local_operations'] = True
        assert client.post(f"/api/cases/{case['id']}/status", headers=admin_headers, json=body).status_code == 200
    batch_id, batch_number = export_cases(client, admin_headers, [case])
    _, accountant = make_accountant(client, admin_headers)
    ack = client.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=accountant, json={
        'notes': 'تأیید', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب پرداخت جزئیات'}]})
    assert ack.status_code == 200, ack.text

    report = client.get('/api/reports/bank-accounts', headers=accountant,
                        params={'bank_account': 'حساب پرداخت جزئیات'}).json()
    payment = next(line for line in report['lines'] if line['reference'] == batch_number)
    assert payment['tractor_plate'] == '77-707ج77'
    assert payment['owner_name'] == 'صاحب تریلی گزارش'
    assert len(report['expense_items']) == 1
    item = report['expense_items'][0]
    assert (item['tractor_plate'], item['owner_name'], item['category_name'], item['amount_rial']) == (
        '77-707ج77', 'صاحب تریلی گزارش', 'هزینه گزارش تریلی', 120000)
    assert item['expense_date_jalali'] and item['line_date_jalali']

    xlsx = client.get('/api/reports/bank-accounts/export.xlsx', headers=accountant,
                      params={'bank_account': 'حساب پرداخت جزئیات'})
    assert xlsx.status_code == 200
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    line_headers = [cell.value for cell in book['BankLines'][1]]
    line_row = dict(zip(line_headers, list(book['BankLines'].iter_rows(min_row=2, values_only=True))[0]))
    assert (line_row['tractor_plate'], line_row['owner_name']) == ('77-707ج77', 'صاحب تریلی گزارش')
    expense_headers = [cell.value for cell in book['Expenses'][1]]
    expense_row = dict(zip(expense_headers, list(book['Expenses'].iter_rows(min_row=2, values_only=True))[0]))
    assert (expense_row['category_name'], expense_row['amount_rial'], expense_row['tractor_plate'],
            expense_row['owner_name']) == ('هزینه گزارش تریلی', 120000, '77-707ج77', 'صاحب تریلی گزارش')

    pdf = client.get('/api/reports/bank-accounts/export.pdf', headers=accountant,
                     params={'bank_account': 'حساب پرداخت جزئیات'})
    assert pdf.status_code == 200
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
