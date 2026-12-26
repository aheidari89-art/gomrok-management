"""Data health check: suspicious rows, automatic simple fixes, permissions and exports."""
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from app.db.session import SessionLocal
from app.models import BankLine, BankReconciliation, ReceivableFollowUp, TruckCase, utcnow
from conftest import make_accountant, make_case

ACCOUNT = 'حساب سلامت'


def make_category(client, headers, name='هزینه سلامت'):
    response = client.post('/api/categories', headers=headers, json={'name': name, 'expense_type': 'VARIABLE'})
    assert response.status_code == 201, response.text
    return response.json()['id']


def make_bank(client, headers, title=ACCOUNT):
    response = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک سلامت', 'account_title': title, 'opening_balance_rial': 0, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_expense(client, headers, case_id, category_id, amount, occurred_at, **extra):
    response = client.post('/api/expenses', headers=headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'category_id': category_id,
        'amount_rial': amount, 'occurred_at': occurred_at, 'description': 'هزینه آزمایشی', **extra})
    assert response.status_code == 201, response.text
    return response.json()


def add_line(client, headers, debit, occurred_at, account=ACCOUNT, **extra):
    response = client.post('/api/bank-lines', headers=headers, json={
        'bank_account': account, 'occurred_at': occurred_at, 'debit_rial': debit, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def health(client, headers, **params):
    response = client.get('/api/reports/data-health', headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def issue_kinds(report):
    return {issue['kind'] for issue in report['issues']}


def test_data_health_clean_database_and_exports(client, admin_headers):
    report = health(client, admin_headers)
    assert report['issues'] == []
    assert report['summary'] == {'total_count': 0, 'fixable_count': 0}
    assert [item['key'] for item in report['counts']] == [
        'ORPHAN_EXPENSE', 'ORPHAN_RECEIPT', 'BAD_AMOUNT', 'UNDEFINED_ACCOUNT',
                'NEGATIVE_BALANCE', 'DUPLICATE_EXPENSE', 'CLOSED_CASE_MOVEMENT', 'STALE_RECONCILIATION', 'ORPHAN_FOLLOWUP'
    ]
    assert report['checked_at_jalali']

    xlsx = client.get('/api/reports/data-health/export.xlsx', headers=admin_headers)
    assert xlsx.status_code == 200, xlsx.text
    assert 'spreadsheetml' in xlsx.headers['content-type']
    workbook = load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ['Summary', 'Issues']
    assert list(workbook['Summary'].values)[0] == ('kind', 'kind_label', 'fixable', 'count')
    assert len(list(workbook['Issues'].values)) == 1
    pdf = client.get('/api/reports/data-health/export.pdf', headers=admin_headers)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers['content-type'].startswith('application/pdf')
    assert pdf.content.startswith(b'%PDF-') and len(pdf.content) > 1500


def test_data_health_finds_issues_and_fixes_simple_ones(client, admin_headers):
    make_bank(client, admin_headers)
    category = make_category(client, admin_headers)
    case = make_case(client, admin_headers, tractor_plate='66-666ب66')
    expense = add_expense(client, admin_headers, case['id'], category, 100000,
                          '2026-12-01T10:00:00+03:30', bank_account='حساب تعریف‌نشده')
    duplicate = add_expense(client, admin_headers, case['id'], category, 100000,
                            '2026-12-01T10:05:00+03:30', bank_account='حساب تعریف‌نشده')
    line_negative = add_line(client, admin_headers, 150000, '2026-12-01T11:00:00+03:30')
    line_matched = add_line(client, admin_headers, 200000, '2026-12-02T11:00:00+03:30')
    matched_expense = add_expense(client, admin_headers, case['id'], category, 200000,
                                  '2026-12-02T10:00:00+03:30', bank_account=ACCOUNT, description='تطبیق‌شونده')
    matched = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line_matched['id'], 'expense_id': matched_expense['id']})
    assert matched.status_code == 200, matched.text

    with SessionLocal() as db:
        db.add(ReceivableFollowUp(target_type='CASE', target_key='missing-case', status='NEW', updated_at=utcnow()))
        db.add(ReceivableFollowUp(target_type='OWNER', target_key='missing-owner', status='NEW', updated_at=utcnow()))
        # Simulate a stale link and an invalid line left by an interrupted operation.
        stale_line = db.get(BankLine, line_matched['id'])
        stale_line.is_deleted = True
        zero_line = db.get(BankLine, line_negative['id'])
        zero_line.debit_rial = 0
        zero_line.credit_rial = 0
        db.get(TruckCase, case['id']).status = 'CLOSED'
        db.commit()

    report = health(client, admin_headers)
    assert {'UNDEFINED_ACCOUNT', 'DUPLICATE_EXPENSE', 'BAD_AMOUNT', 'CLOSED_CASE_MOVEMENT',
            'STALE_RECONCILIATION', 'ORPHAN_FOLLOWUP'} <= issue_kinds(report)
    closed_issues = [issue for issue in report['issues'] if issue['kind'] == 'CLOSED_CASE_MOVEMENT']
    assert len(closed_issues) == 3 and all(issue['reference'] == case['case_number'] for issue in closed_issues)
    assert report['summary']['total_count'] == len(report['issues'])
    assert report['summary']['fixable_count'] == 3
    undefined = next(issue for issue in report['issues'] if issue['kind'] == 'UNDEFINED_ACCOUNT')
    assert 'حساب تعریف‌نشده' in undefined['message']
    duplicate_issue = next(issue for issue in report['issues'] if issue['kind'] == 'DUPLICATE_EXPENSE')
    assert duplicate_issue['entity_id'] == duplicate['id']
    assert duplicate_issue['reference'] == case['case_number']

    xlsx = client.get('/api/reports/data-health/export.xlsx', headers=admin_headers)
    assert xlsx.status_code == 200, xlsx.text
    workbook = load_workbook(BytesIO(xlsx.content))
    issue_rows = list(workbook['Issues'].values)
    assert len(issue_rows) == len(report['issues']) + 1
    assert {'STALE_RECONCILIATION', 'ORPHAN_FOLLOWUP'} <= {row[0] for row in issue_rows[1:]}
    pdf = client.get('/api/reports/data-health/export.pdf', headers=admin_headers)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b'%PDF-')

    fixed = client.post('/api/reports/data-health/fix', headers=admin_headers)
    assert fixed.status_code == 200, fixed.text
    assert fixed.json() == {'fixed_count': 3, 'reconciliation_links_removed': 1, 'followups_removed': 2}
    after = health(client, admin_headers)
    assert 'STALE_RECONCILIATION' not in issue_kinds(after)
    assert 'ORPHAN_FOLLOWUP' not in issue_kinds(after)
    assert after['summary']['fixable_count'] == 0
    assert {'UNDEFINED_ACCOUNT', 'DUPLICATE_EXPENSE', 'BAD_AMOUNT', 'CLOSED_CASE_MOVEMENT'} <= issue_kinds(after)
    with SessionLocal() as db:
        assert db.query(BankReconciliation).filter(BankReconciliation.bank_line_id == line_matched['id']).count() == 0

    # The fix is recorded in the audit log and does nothing when there is no simple issue.
    logs = client.get('/api/audit-logs', headers=admin_headers, params={'action': 'FIX_DATA_HEALTH'}).json()
    assert len(logs) == 1 and 'reconciliation_links' in logs[0]['new_value']
    again = client.post('/api/reports/data-health/fix', headers=admin_headers)
    assert again.json() == {'fixed_count': 0, 'reconciliation_links_removed': 0, 'followups_removed': 0}


def test_data_health_detects_invalid_link_blank_account_and_keeps_valid_followup(client, admin_headers):
    bank = make_bank(client, admin_headers, 'حساب بررسی تازه')
    category = make_category(client, admin_headers, 'هزینه بررسی تازه')
    case = make_case(client, admin_headers, tractor_plate='55-555ط55')
    owner = client.post('/api/owners', headers=admin_headers, json={'name': 'صاحب بار بررسی تازه'}).json()
    zero_expense = add_expense(client, admin_headers, case['id'], category, 0,
                               '2026-12-05T10:00:00+03:30', bank_account=bank['account_title'])
    line = client.post('/api/bank-lines', headers=admin_headers, json={
        'bank_account': bank['account_title'], 'occurred_at': '2026-12-05T11:00:00+03:30',
        'debit_rial': 75000, 'description': 'خط بررسی تازه'})
    assert line.status_code == 201, line.text
    matched = client.post('/api/reports/bank-reconciliation/match', headers=admin_headers, json={
        'bank_line_id': line.json()['id'], 'expense_id': zero_expense['id']})
    assert matched.status_code == 200, matched.text
    blank_line = client.post('/api/bank-lines', headers=admin_headers, json={
        'bank_account': bank['account_title'], 'occurred_at': '2026-12-05T12:00:00+03:30',
        'credit_rial': 90000, 'description': 'خط بدون حساب'})
    assert blank_line.status_code == 201, blank_line.text

    with SessionLocal() as db:
        db.get(BankLine, blank_line.json()['id']).bank_account = '   '
        # A valid owner follow-up (including the no-owner key) must survive the fix.
        db.add(ReceivableFollowUp(target_type='OWNER', target_key='none', status='NEW', updated_at=utcnow()))
        db.add(ReceivableFollowUp(target_type='OWNER', target_key=owner['id'], status='CALLED', updated_at=utcnow()))
        db.add(ReceivableFollowUp(target_type='CASE', target_key='missing-case', status='NEW', updated_at=utcnow()))
        db.add(ReceivableFollowUp(target_type='BAD', target_key='x', status='NEW', updated_at=utcnow()))
        db.commit()

    report = health(client, admin_headers)
    stale = [issue for issue in report['issues'] if issue['kind'] == 'STALE_RECONCILIATION']
    assert len(stale) == 1 and stale[0]['message'].startswith('این تطبیق')
    undefined = [issue for issue in report['issues'] if issue['kind'] == 'UNDEFINED_ACCOUNT']
    assert any(issue['entity_id'] == blank_line.json()['id'] and 'تعیین نشده' in issue['message'] for issue in undefined)
    followups = [issue for issue in report['issues'] if issue['kind'] == 'ORPHAN_FOLLOWUP']
    assert {issue['entity_id'] for issue in followups} == {'CASE:missing-case', 'BAD:x'}
    assert report['summary']['fixable_count'] == 3

    fixed = client.post('/api/reports/data-health/fix', headers=admin_headers)
    assert fixed.status_code == 200, fixed.text
    assert fixed.json() == {'fixed_count': 3, 'reconciliation_links_removed': 1, 'followups_removed': 2}
    after = health(client, admin_headers)
    assert 'STALE_RECONCILIATION' not in issue_kinds(after)
    assert 'ORPHAN_FOLLOWUP' not in issue_kinds(after)
    # The invalid expense and blank line are reported, but not deleted by the automatic fix.
    assert {'BAD_AMOUNT', 'UNDEFINED_ACCOUNT'} <= issue_kinds(after)
    with SessionLocal() as db:
        assert db.query(BankReconciliation).filter(BankReconciliation.bank_line_id == line.json()['id']).count() == 0
        assert db.get(BankLine, blank_line.json()['id']) is not None
        keys = {(row.target_type, row.target_key) for row in db.query(ReceivableFollowUp).all()}
        assert keys == {('OWNER', 'none'), ('OWNER', owner['id'])}


def test_data_health_negative_balance_and_permissions(client, admin_headers):
    make_bank(client, admin_headers)
    add_line(client, admin_headers, 50000, '2026-12-03T09:00:00+03:30')
    report = health(client, admin_headers)
    negative = [issue for issue in report['issues'] if issue['kind'] == 'NEGATIVE_BALANCE']
    assert len(negative) == 1 and 'منفی' in negative[0]['message']
    assert negative[0]['entity_type'] == 'BankAccount' and negative[0]['reference'] == ACCOUNT

    for username, role in (('recorder-health', 'RECORDER'), ('operations-health', 'OPERATIONS_MANAGER')):
        created = client.post('/api/users', headers=admin_headers, json={
            'username': username, 'password': 'Health-Password-123!', 'full_name': username, 'role': role})
        assert created.status_code == 201, created.text
        token = client.post('/api/auth/login', json={
            'username': username, 'password': 'Health-Password-123!'}).json()['access_token']
        headers = {'Authorization': f'Bearer {token}'}
        expected = 403 if role == 'RECORDER' else 200
        assert client.get('/api/reports/data-health', headers=headers).status_code == expected
        assert client.get('/api/reports/data-health/export.xlsx', headers=headers).status_code == expected
        assert client.post('/api/reports/data-health/fix', headers=headers).status_code == 403

    _, accountant = make_accountant(client, admin_headers)
    assert client.get('/api/reports/data-health', headers=accountant).status_code == 200
    assert client.get('/api/reports/data-health/export.pdf', headers=accountant).status_code == 200
    assert client.post('/api/reports/data-health/fix', headers=accountant).status_code == 403
