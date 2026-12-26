"""Bank reconciliation: preview report, automatic/manual matching, persistence and exports."""
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from app.db.session import SessionLocal
from app.models import BankLine
from conftest import make_accountant, make_case

ACCOUNT = 'حساب مغایرت'


def make_category(client, headers, name='هزینه مغایرت'):
    response = client.post('/api/categories', headers=headers, json={'name': name, 'expense_type': 'VARIABLE'})
    assert response.status_code == 201, response.text
    return response.json()['id']


def make_bank(client, headers, title=ACCOUNT):
    response = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک مغایرت', 'account_title': title, 'opening_balance_rial': 0, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_case(client, headers, plate='11-111ب11'):
    return make_case(client, headers, tractor_plate=plate)


def add_expense(client, headers, case_id, category_id, amount, occurred_at, bank_account=ACCOUNT, description='هزینه آزمایشی'):
    response = client.post('/api/expenses', headers=headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'category_id': category_id,
        'amount_rial': amount, 'occurred_at': occurred_at, 'bank_account': bank_account, 'description': description})
    assert response.status_code == 201, response.text
    return response.json()


def add_line(client, headers, debit, occurred_at, account=ACCOUNT, **extra):
    payload = {'bank_account': account, 'occurred_at': occurred_at, 'debit_rial': debit, **extra}
    response = client.post('/api/bank-lines', headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def report(client, headers, **params):
    response = client.get('/api/reports/bank-reconciliation', headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_bank_reconciliation_auto_manual_unmatch_and_cleanup(client, admin_headers):
    make_bank(client, admin_headers)
    category = make_category(client, admin_headers)
    case = add_case(client, admin_headers)
    case_number = case['case_number']
    expense_auto = add_expense(client, admin_headers, case['id'], category, 100000, '2026-12-01T10:00:00+03:30')
    expense_manual = add_expense(client, admin_headers, case['id'], category, 200000, '2026-12-03T11:00:00+03:30')
    expense_no_line = add_expense(client, admin_headers, case['id'], category, 300000, '2026-12-04T12:00:00+03:30')
    line_auto = add_line(client, admin_headers, 100000, '2026-12-02T09:00:00+03:30', description='پرداخت اول')
    line_manual = add_line(client, admin_headers, 250000, '2026-12-03T13:00:00+03:30', description='پرداخت دوم', reference='TRX-2')
    add_line(client, admin_headers, 0, '2026-12-03T14:00:00+03:30', credit_rial=50000, description='واریز')

    initial = report(client, admin_headers)
    assert initial['summary'] == {
        'lines_count': 2, 'lines_total_rial': 350000,
        'matched_lines_count': 0, 'matched_lines_total_rial': 0,
        'unmatched_lines_count': 2, 'unmatched_lines_total_rial': 350000,
        'without_statement_count': 3, 'without_statement_total_rial': 600000}
    assert {item['id'] for item in initial['without_statement']} == {
        expense_auto['id'], expense_manual['id'], expense_no_line['id']}
    # Withdrawal lines are listed newest first; only the same-amount expense is suggested.
    assert [line['id'] for line in initial['lines']] == [line_manual['id'], line_auto['id']]
    candidate_line = next(line for line in initial['lines'] if line['id'] == line_auto['id'])
    assert candidate_line['status'] == 'NO_INVOICE' and candidate_line['status_label'] == 'بدون صورت‌حساب'
    assert candidate_line['suggested_expense_ids'] == [expense_auto['id']]
    assert 'expense' not in candidate_line and 'suggested_expense_id' not in candidate_line
    manual_preview = next(line for line in initial['lines'] if line['id'] == line_manual['id'])
    assert manual_preview['suggested_expense_ids'] == [] and manual_preview['expenses'] == []

    auto = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert auto.status_code == 200, auto.text
    assert auto.json() == {'matched_count': 1, 'matched_total_rial': 100000, 'unmatched_count': 1}
    after_auto = report(client, admin_headers)
    matched_line = next(line for line in after_auto['lines'] if line['id'] == line_auto['id'])
    assert matched_line['status'] == 'MATCHED' and matched_line['match_type'] == 'AUTO'
    assert matched_line['match_type_label'] == 'خودکار'
    assert [expense['id'] for expense in matched_line['expenses']] == [expense_auto['id']]
    assert matched_line['expenses'][0]['case_number'] == case_number
    assert matched_line['matched_by_name'] == 'مدیر سامانه'
    assert after_auto['summary']['matched_lines_count'] == 1
    assert after_auto['summary']['unmatched_lines_count'] == 1
    assert after_auto['summary']['without_statement_count'] == 2
    assert {item['id'] for item in after_auto['without_statement']} == {expense_manual['id'], expense_no_line['id']}

    # Running auto-match again does not duplicate a saved match.
    again = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert again.status_code == 200 and again.json()['matched_count'] == 0

    manual = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line_manual['id'], 'expense_id': expense_manual['id']})
    assert manual.status_code == 200, manual.text
    assert manual.json()['match_type'] == 'MANUAL' and manual.json()['amount_rial'] == 200000
    assert 'expense_id' not in manual.json() and manual.json()['expense_ids'] == [expense_manual['id']]
    saved = report(client, admin_headers)
    manual_line = next(line for line in saved['lines'] if line['id'] == line_manual['id'])
    assert (manual_line['status'], manual_line['match_type'], manual_line['match_type_label']) == (
        'MATCHED', 'MANUAL', 'دستی')
    assert [expense['id'] for expense in manual_line['expenses']] == [expense_manual['id']]
    assert saved['summary']['matched_lines_count'] == 2
    assert saved['summary']['unmatched_lines_count'] == 0
    assert [item['id'] for item in saved['without_statement']] == [expense_no_line['id']]

    # One line and one expense can each have only one active match.
    duplicate_line = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line_auto['id'], 'expense_id': expense_no_line['id']})
    assert duplicate_line.status_code == 409 and 'قبلاً تطبیق شده' in duplicate_line.json()['detail']
    extra_line = add_line(client, admin_headers, 300000, '2026-12-04T12:00:00+03:30', description='پرداخت سوم')
    duplicate_expense = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': extra_line['id'], 'expense_id': expense_manual['id']})
    assert duplicate_expense.status_code == 409 and 'قبلاً به یک ردیف' in duplicate_expense.json()['detail']

    removed = client.delete(f"/api/reports/bank-reconciliation/match/{line_manual['id']}", headers=admin_headers)
    assert removed.status_code == 200 and removed.json() == {'bank_line_id': line_manual['id'], 'removed_count': 1}
    after_unmatch = report(client, admin_headers)
    assert {item['id'] for item in after_unmatch['without_statement']} == {expense_manual['id'], expense_no_line['id']}
    assert client.delete(f"/api/reports/bank-reconciliation/match/{line_manual['id']}", headers=admin_headers).status_code == 404

    # Editing a matched line's amount clears its stale match.
    current_line = next(line for line in client.get('/api/bank-lines', headers=admin_headers).json()
                        if line['id'] == line_auto['id'])
    patched = client.patch(f"/api/bank-lines/{line_auto['id']}", headers=admin_headers, json={
        'debit_rial': 100001, 'version': current_line['version']})
    assert patched.status_code == 200, patched.text
    after_patch = report(client, admin_headers)
    patched_line = next(line for line in after_patch['lines'] if line['id'] == line_auto['id'])
    assert patched_line['status'] == 'NO_INVOICE' and patched_line['expenses'] == []
    assert expense_auto['id'] in {item['id'] for item in after_patch['without_statement']}

    # Deleting a bank line also clears its match.
    assert client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line_manual['id'], 'expense_id': expense_manual['id']}).status_code == 200
    assert client.delete(f"/api/bank-lines/{line_manual['id']}", headers=admin_headers).status_code == 200
    after_delete = report(client, admin_headers)
    assert expense_manual['id'] in {item['id'] for item in after_delete['without_statement']}
    assert len(after_delete['lines']) == 2

    # Date and account filters scope the report and matching.
    filtered = report(client, admin_headers, bank_account=ACCOUNT,
                      from_date='2026-12-04T00:00:00+03:30', to_date='2026-12-04T23:59:00+03:30')
    assert filtered['summary']['lines_count'] == 1 and filtered['lines'][0]['id'] == extra_line['id']
    assert report(client, admin_headers, bank_account='حساب دیگر')['summary']['lines_count'] == 0

    # Validation of manual match inputs.
    assert client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': 'missing-line', 'expense_id': expense_no_line['id']}).status_code == 404
    assert client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': extra_line['id'], 'expense_id': 'missing-expense'}).status_code == 404
    credit_line = client.post('/api/bank-lines', headers=admin_headers, json={
        'bank_account': ACCOUNT, 'occurred_at': '2026-12-05T09:00:00+03:30', 'credit_rial': 90000})
    assert credit_line.status_code == 201
    credit_match = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': credit_line.json()['id'], 'expense_id': expense_no_line['id']})
    assert credit_match.status_code == 422 and 'برداشت' in credit_match.json()['detail']


def test_auto_match_respects_amount_date_account_and_uniqueness(client, admin_headers):
    make_bank(client, admin_headers, 'حساب الف')
    make_bank(client, admin_headers, 'حساب ب')
    category = make_category(client, admin_headers, 'هزینه قواعد تطبیق')
    case = add_case(client, admin_headers, '22-222ب22')
    old = add_expense(client, admin_headers, case['id'], category, 100000, '2026-12-01T10:00:00+03:30', bank_account='حساب الف')
    other_bank = add_expense(client, admin_headers, case['id'], category, 120000, '2026-12-05T10:00:00+03:30', bank_account='حساب ب')
    no_bank = add_expense(client, admin_headers, case['id'], category, 130000, '2026-12-05T10:00:00+03:30', bank_account=None)
    duplicate_amount_1 = add_expense(client, admin_headers, case['id'], category, 140000, '2026-12-05T10:00:00+03:30', bank_account='حساب الف')
    duplicate_amount_2 = add_expense(client, admin_headers, case['id'], category, 140000, '2026-12-05T11:00:00+03:30', bank_account='حساب الف')
    add_line(client, admin_headers, 100000, '2026-12-10T09:00:00+03:30', account='حساب الف')  # 9 days later
    add_line(client, admin_headers, 120000, '2026-12-05T09:00:00+03:30', account='حساب الف')  # other account
    line_no_bank = add_line(client, admin_headers, 130000, '2026-12-05T09:00:00+03:30', account='حساب الف')
    add_line(client, admin_headers, 140000, '2026-12-05T09:00:00+03:30', account='حساب الف')
    add_line(client, admin_headers, 140000, '2026-12-05T09:30:00+03:30', account='حساب الف')
    add_line(client, admin_headers, 140000, '2026-12-05T10:00:00+03:30', account='حساب الف')

    response = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()['matched_count'] == 3 and response.json()['unmatched_count'] == 3

    saved = report(client, admin_headers)
    by_line = {line['id']: line for line in saved['lines']}
    matched_expense_ids = {expense['id'] for line in saved['lines'] for expense in line['expenses']}
    assert matched_expense_ids == {no_bank['id'], duplicate_amount_1['id'], duplicate_amount_2['id']}
    assert [expense['id'] for expense in by_line[line_no_bank['id']]['expenses']] == [no_bank['id']]
    unmatched_ids = {item['id'] for item in saved['without_statement']}
    assert unmatched_ids == {old['id'], other_bank['id']}
    # Two duplicate expenses are used once each; the third duplicate line stays without an expense.
    extra_duplicate_line = next(line for line in saved['lines']
                                if line['debit_rial'] == 140000 and line['status'] == 'NO_INVOICE')
    assert extra_duplicate_line['expenses'] == []


def test_bank_reconciliation_date_filter_and_exports(client, admin_headers):
    make_bank(client, admin_headers)
    category = make_category(client, admin_headers, 'هزینه خروجی مغایرت')
    case = add_case(client, admin_headers, '33-333ب33')
    matched_expense = add_expense(client, admin_headers, case['id'], category, 500000, '2026-12-01T10:00:00+03:30')
    unmatched_expense = add_expense(client, admin_headers, case['id'], category, 700000, '2026-12-02T10:00:00+03:30')
    line = add_line(client, admin_headers, 500000, '2026-12-01T12:00:00+03:30', description='خرید تجهیزات')
    add_line(client, admin_headers, 900000, '2026-12-02T12:00:00+03:30', description='پرداخت بدون هزینه')
    assert client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers).json()['matched_count'] == 1
    preview = report(client, admin_headers)
    assert preview['lines'][0]['status'] == 'NO_INVOICE' or preview['lines'][1]['status'] == 'NO_INVOICE'

    xlsx = client.get('/api/reports/bank-reconciliation/export.xlsx', headers=admin_headers)
    assert xlsx.status_code == 200, xlsx.text
    assert 'spreadsheetml' in xlsx.headers['content-type']
    workbook = load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ['Summary', 'BankLines', 'MatchedExpenses', 'WithoutStatement']
    summary_values = list(workbook['Summary'].values)
    assert summary_values[0] == ('metric', 'count', 'total_rial')
    assert summary_values[1] == ('bank_lines', 2, 1400000)
    assert summary_values[2] == ('matched_lines', 1, 500000)
    assert summary_values[3] == ('unmatched_lines_without_invoice', 1, 900000)
    assert summary_values[4] == ('expenses_without_statement', 1, 700000)
    line_rows = list(workbook['BankLines'].values)
    assert len(line_rows) == 3 and 'بدون صورت‌حساب' in {row[8] for row in line_rows[1:]}
    matched_rows = list(workbook['MatchedExpenses'].values)
    assert len(matched_rows) == 2 and matched_rows[1][5] == matched_expense['id'] and matched_rows[1][14] == 500000
    assert len(list(workbook['WithoutStatement'].values)) == 2

    filtered_xlsx = client.get('/api/reports/bank-reconciliation/export.xlsx', headers=admin_headers, params={
        'from_date': '2026-12-02T00:00:00+03:30', 'to_date': '2026-12-02T23:59:00+03:30'})
    assert filtered_xlsx.status_code == 200
    filtered = report(client, admin_headers, from_date='2026-12-02T00:00:00+03:30',
                      to_date='2026-12-02T23:59:00+03:30')
    assert filtered['summary']['lines_count'] == 1
    assert filtered['summary']['unmatched_lines_count'] == 1
    assert filtered['lines'][0]['date_jalali'] == '1405/09/11'

    pdf = client.get('/api/reports/bank-reconciliation/export.pdf', headers=admin_headers)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers['content-type'].startswith('application/pdf')
    assert pdf.content.startswith(b'%PDF-') and len(pdf.content) > 1500
    filtered_pdf = client.get('/api/reports/bank-reconciliation/export.pdf', headers=admin_headers, params={
        'bank_account': ACCOUNT, 'from_date': '2026-12-02T00:00:00+03:30', 'to_date': '2026-12-02T23:59:00+03:30'})
    assert filtered_pdf.status_code == 200 and filtered_pdf.content.startswith(b'%PDF-')


def test_group_match_one_line_to_case_expenses(client, admin_headers):
    make_bank(client, admin_headers, 'حساب گروهی')
    category = make_category(client, admin_headers, 'هزینه گروهی')
    case_a = add_case(client, admin_headers, '44-444ب44')
    case_b = add_case(client, admin_headers, '55-555ب55')
    first = add_expense(client, admin_headers, case_a['id'], category, 120000,
                        '2026-12-01T10:00:00+03:30', bank_account='حساب گروهی')
    second = add_expense(client, admin_headers, case_a['id'], category, 180000,
                         '2026-12-01T11:00:00+03:30', bank_account='حساب گروهی')
    other = add_expense(client, admin_headers, case_b['id'], category, 50000,
                        '2026-12-01T12:00:00+03:30', bank_account='حساب گروهی')
    line = add_line(client, admin_headers, 300000, '2026-12-02T09:00:00+03:30',
                    account='حساب گروهی', description='پرداخت تریلی')

    preview = next(item for item in report(client, admin_headers)['lines'] if item['id'] == line['id'])
    assert preview['status'] == 'NO_INVOICE'
    assert preview['suggested_expense_ids'] == [first['id'], second['id']]

    auto = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert auto.status_code == 200, auto.text
    assert auto.json() == {'matched_count': 1, 'matched_total_rial': 300000, 'unmatched_count': 0}
    matched = next(item for item in report(client, admin_headers)['lines'] if item['id'] == line['id'])
    assert matched['status'] == 'MATCHED' and matched['match_type'] == 'AUTO'
    assert [expense['id'] for expense in matched['expenses']] == [first['id'], second['id']]
    saved = report(client, admin_headers)
    assert [item['id'] for item in saved['without_statement']] == [other['id']]

    removed = client.delete(f"/api/reports/bank-reconciliation/match/{line['id']}", headers=admin_headers)
    assert removed.json() == {'bank_line_id': line['id'], 'removed_count': 2}

    mixed = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line['id'], 'expense_ids': [first['id'], other['id']]})
    assert mixed.status_code == 422 and 'یک پرونده' in mixed.json()['detail']
    manual = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line['id'], 'expense_ids': [first['id'], second['id']]})
    assert manual.status_code == 200, manual.text
    assert manual.json()['expense_ids'] == [first['id'], second['id']]
    assert manual.json()['amount_rial'] == 300000
    after_manual = report(client, admin_headers)
    manual_line = next(item for item in after_manual['lines'] if item['id'] == line['id'])
    assert manual_line['match_type'] == 'MANUAL' and len(manual_line['expenses']) == 2

    extra_line = add_line(client, admin_headers, 120000, '2026-12-02T10:00:00+03:30', account='حساب گروهی')
    duplicate = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': extra_line['id'], 'expense_ids': [first['id']]})
    assert duplicate.status_code == 409

    xlsx = client.get('/api/reports/bank-reconciliation/export.xlsx', headers=admin_headers)
    assert xlsx.status_code == 200, xlsx.text
    book = load_workbook(BytesIO(xlsx.content))
    rows = list(book['BankLines'].values)
    group_row = next(row for row in rows if row[0] == line['id'])
    assert group_row[7] == 300000 and group_row[13] == 2 and group_row[14] == 300000
    matched_rows = [row for row in list(book['MatchedExpenses'].values)[1:] if row[0] == line['id']]
    assert {row[5] for row in matched_rows} == {first['id'], second['id']}
    assert sum(row[14] for row in matched_rows) == 300000
    pdf = client.get('/api/reports/bank-reconciliation/export.pdf', headers=admin_headers)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b'%PDF-')


def test_group_match_selects_matching_subset_of_case_expenses(client, admin_headers):
    make_bank(client, admin_headers, 'حساب زیرمجموعه')
    category = make_category(client, admin_headers, 'هزینه زیرمجموعه')
    case = add_case(client, admin_headers, '46-646ب46')
    first = add_expense(client, admin_headers, case['id'], category, 100000,
                        '2026-12-01T10:00:00+03:30', bank_account='حساب زیرمجموعه')
    second = add_expense(client, admin_headers, case['id'], category, 150000,
                         '2026-12-01T11:00:00+03:30', bank_account='حساب زیرمجموعه')
    third = add_expense(client, admin_headers, case['id'], category, 50000,
                        '2026-12-01T12:00:00+03:30', bank_account='حساب زیرمجموعه')
    line = add_line(client, admin_headers, 250000, '2026-12-02T09:00:00+03:30',
                    account='حساب زیرمجموعه', description='پرداخت بخشی از هزینه‌های پرونده')

    preview = next(item for item in report(client, admin_headers)['lines'] if item['id'] == line['id'])
    assert preview['suggested_expense_ids'] == [first['id'], second['id']]
    auto = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert auto.status_code == 200 and auto.json()['matched_count'] == 1, auto.text
    matched = next(item for item in report(client, admin_headers)['lines'] if item['id'] == line['id'])
    assert [expense['id'] for expense in matched['expenses']] == [first['id'], second['id']]
    assert [item['id'] for item in report(client, admin_headers)['without_statement']] == [third['id']]


def test_bank_reconciliation_permissions_and_empty_accounts(client, admin_headers):
    # Recorder and operations manager cannot read or change reconciliation.
    for username, role in (('recorder-recon', 'RECORDER'), ('operations-recon', 'OPERATIONS_MANAGER')):
        created = client.post('/api/users', headers=admin_headers, json={
            'username': username, 'password': 'Reconcile-Password-123!', 'full_name': username, 'role': role})
        assert created.status_code == 201, created.text
        token = client.post('/api/auth/login', json={
            'username': username, 'password': 'Reconcile-Password-123!'}).json()['access_token']
        headers = {'Authorization': f'Bearer {token}'}
        assert client.get('/api/reports/bank-reconciliation', headers=headers).status_code == 403
        assert client.post('/api/reports/bank-reconciliation/auto-match', headers=headers).status_code == 403
        assert client.post('/api/reports/bank-reconciliation/match', headers=headers, json={
            'bank_line_id': 'x', 'expense_id': 'y'}).status_code == 403
        assert client.delete('/api/reports/bank-reconciliation/match/x', headers=headers).status_code == 403
        assert client.get('/api/reports/bank-reconciliation/export.xlsx', headers=headers).status_code == 403
        assert client.get('/api/reports/bank-reconciliation/export.pdf', headers=headers).status_code == 403

    # With no bank accounts the preview is empty and the PDF export returns not found.
    empty = report(client, admin_headers)
    assert empty['available_accounts'] == [] and empty['summary']['lines_count'] == 0
    assert client.get('/api/reports/bank-reconciliation/export.pdf', headers=admin_headers).status_code == 404
    assert client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers).json()['matched_count'] == 0

    # Accountant has full access once an account exists.
    make_bank(client, admin_headers)
    _, accountant = make_accountant(client, admin_headers)
    assert client.get('/api/reports/bank-reconciliation', headers=accountant).status_code == 200
    assert client.post('/api/reports/bank-reconciliation/auto-match', headers=accountant).status_code == 200
    assert client.get('/api/reports/bank-reconciliation/export.xlsx', headers=accountant).status_code == 200
    assert client.get('/api/reports/bank-reconciliation/export.pdf', headers=accountant).status_code == 200


def test_auto_match_respects_line_case(client, admin_headers):
    make_bank(client, admin_headers, 'حساب پرونده')
    category = make_category(client, admin_headers, 'هزینه پرونده خط')
    case_a = add_case(client, admin_headers, '77-777ب77')
    case_b = add_case(client, admin_headers, '88-888ب88')
    other_case_expense = add_expense(client, admin_headers, case_b['id'], category, 100000,
                                     '2026-12-05T09:00:00+03:30', bank_account='حساب پرونده')
    same_case_expense = add_expense(client, admin_headers, case_a['id'], category, 100000,
                                    '2026-12-05T11:00:00+03:30', bank_account='حساب پرونده')
    line = add_line(client, admin_headers, 100000, '2026-12-05T10:00:00+03:30', account='حساب پرونده')
    with SessionLocal() as db:
        db.get(BankLine, line['id']).truck_case_id = case_a['id']
        db.commit()
    preview = next(item for item in report(client, admin_headers)['lines'] if item['id'] == line['id'])
    assert preview['suggested_expense_ids'] == [same_case_expense['id']]
    auto = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert auto.status_code == 200 and auto.json()['matched_count'] == 1
    matched = next(item for item in report(client, admin_headers)['lines'] if item['id'] == line['id'])
    assert [expense['id'] for expense in matched['expenses']] == [same_case_expense['id']]

    # A payment line tied to a case must not take an equal expense from another case.
    second_line = add_line(client, admin_headers, 100000, '2026-12-06T10:00:00+03:30', account='حساب پرونده')
    with SessionLocal() as db:
        db.get(BankLine, second_line['id']).truck_case_id = case_a['id']
        db.commit()
    again = client.post('/api/reports/bank-reconciliation/auto-match', headers=admin_headers)
    assert again.status_code == 200 and again.json()['matched_count'] == 0
    assert other_case_expense['id'] in {item['id'] for item in report(client, admin_headers)['without_statement']}

    # Older payment lines without a case id read the case number from their description.
    old_case_expense = add_expense(client, admin_headers, case_b['id'], category, 200000,
                                   '2026-12-07T09:00:00+03:30', bank_account='حساب پرونده')
    add_expense(client, admin_headers, case_a['id'], category, 200000,
                '2026-12-07T09:00:00+03:30', bank_account='حساب پرونده')
    old_line = add_line(client, admin_headers, 200000, '2026-12-07T10:00:00+03:30', account='حساب پرونده',
                        title='پرداخت هزینه تریلی',
                        description=f"پرداخت هزینه تریلی {case_b['case_number']} - بسته B-1")
    old_preview = next(item for item in report(client, admin_headers)['lines'] if item['id'] == old_line['id'])
    assert old_preview['suggested_expense_ids'] == [old_case_expense['id']]
