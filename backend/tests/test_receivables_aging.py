"""Receivables aging report: open case debts per owner, bucket totals, Excel and PDF."""
from io import BytesIO
from uuid import uuid4

import openpyxl
from conftest import make_accountant, make_case


def make_owner(client, headers, name):
    response = client.post('/api/owners', headers=headers, json={'name': name})
    assert response.status_code == 201, response.text
    return response.json()


def make_category(client, headers, name='هزینه سن بدهی'):
    response = client.post('/api/categories', headers=headers, json={
        'name': name, 'expense_type': 'FIXED', 'default_amount_rial': 100000, 'amount_editable': True,
        'requires_attachment': False, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_expense(client, headers, case_id, category_id, amount, occurred_at):
    response = client.post('/api/expenses', headers=headers, json={
        'truck_case_id': case_id, 'category_id': category_id, 'amount_rial': amount,
        'occurred_at': occurred_at, 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def add_receipt(client, headers, case_id, amount):
    response = client.post('/api/receipts', headers=headers, json={
        'truck_case_id': case_id, 'amount_rial': amount, 'receipt_type': 'CASH',
        'occurred_at': '2026-12-01T10:00:00+03:30', 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def seed_debts(client, headers):
    owner_a = make_owner(client, headers, 'صاحب بار الف')
    owner_b = make_owner(client, headers, 'صاحب بار ب')
    category = make_category(client, headers)
    # Open cases older than 90 days, 31-60 days, and one fully paid (excluded).
    old_case = make_case(client, headers, tractor_plate='11-111الف11', entry_at='2026-08-01T10:00:00+03:30')
    mid_case = make_case(client, headers, tractor_plate='22-222ب22', entry_at='2026-11-08T10:00:00+03:30')
    paid_case = make_case(client, headers, tractor_plate='33-333ج33', entry_at='2026-09-01T10:00:00+03:30')
    for case, owner in ((old_case, owner_a), (mid_case, owner_a), (paid_case, owner_b)):
        response = client.patch(f"/api/cases/{case['id']}", headers=headers,
                                json={'cargo_owner_id': owner['id'], 'version': case['version']})
        assert response.status_code == 200, response.text
    add_expense(client, headers, old_case['id'], category['id'], 500000, '2026-08-02T10:00:00+03:30')
    add_receipt(client, headers, old_case['id'], 200000)
    add_expense(client, headers, mid_case['id'], category['id'], 300000, '2026-11-09T10:00:00+03:30')
    add_expense(client, headers, paid_case['id'], category['id'], 150000, '2026-09-02T10:00:00+03:30')
    add_receipt(client, headers, paid_case['id'], 150000)
    return old_case, mid_case, paid_case


AS_OF = {'as_of': '2026-12-25T12:00:00+03:30'}


def test_aging_report_buckets_owners_and_totals(client, admin_headers):
    old_case, mid_case, _ = seed_debts(client, admin_headers)
    report = client.get('/api/reports/receivables-aging', headers=admin_headers, params=AS_OF)
    assert report.status_code == 200, report.text
    data = report.json()
    assert data['as_of_jalali'] == '1405/10/04'
    assert data['due_days'] == 60
    assert [b['key'] for b in data['buckets']] == ['d0_30', 'd31_60', 'd61_90', 'd91_plus']

    cases = {c['case_id']: c for c in data['cases']}
    assert set(cases) == {old_case['id'], mid_case['id']}
    assert (cases[old_case['id']]['age_days'], cases[old_case['id']]['bucket'],
            cases[old_case['id']]['debt_rial'], cases[old_case['id']]['overdue']) == (146, 'd91_plus', 300000, True)
    assert (cases[mid_case['id']]['age_days'], cases[mid_case['id']]['bucket'],
            cases[mid_case['id']]['debt_rial'], cases[mid_case['id']]['overdue']) == (47, 'd31_60', 300000, False)

    owner = next(o for o in data['owners'] if o['owner_name'] == 'صاحب بار الف')
    assert (owner['case_count'], owner['debt_rial'], owner['overdue_rial'], owner['oldest_days']) == (2, 600000, 300000, 146)
    assert owner['buckets'] == {'d0_30': 0, 'd31_60': 300000, 'd61_90': 0, 'd91_plus': 300000}
    assert data['totals'] == {
        'debt_rial': 600000, 'overdue_rial': 300000, 'case_count': 2,
        'buckets': {'d0_30': 0, 'd31_60': 300000, 'd61_90': 0, 'd91_plus': 300000},
    }
    assert data['owner_totals'] == data['totals']

    # An earlier date has no debt yet for the mid case and a smaller age for the old case.
    earlier = client.get('/api/reports/receivables-aging', headers=admin_headers,
                         params={'as_of': '2026-11-20T12:00:00+03:30'}).json()
    earlier_cases = {c['case_id']: c for c in earlier['cases']}
    assert earlier_cases[old_case['id']]['age_days'] == 111
    assert earlier_cases[mid_case['id']]['age_days'] == 12 and earlier_cases[mid_case['id']]['bucket'] == 'd0_30'
    assert earlier['totals']['debt_rial'] == 600000


def test_aging_report_excel_pdf_and_empty(client, admin_headers):
    seed_debts(client, admin_headers)

    xlsx = client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers, params=AS_OF)
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert book.sheetnames == ['Owners', 'Cases']
    owner_rows = list(book['Owners'].iter_rows(values_only=True))
    headers = owner_rows[0]
    assert 'd0_30' in headers and 'd91_plus' in headers
    owner_a = next(dict(zip(headers, row)) for row in owner_rows[1:] if row[1] == 'صاحب بار الف')
    assert (owner_a['debt_rial'], owner_a['overdue_rial'], owner_a['d91_plus'], owner_a['oldest_days']) == (600000, 300000, 300000, 146)
    totals_row = owner_rows[-1]
    assert totals_row[1] == 'جمع' and totals_row[3] == 600000
    case_rows = list(book['Cases'].iter_rows(values_only=True))
    case_headers = case_rows[0]
    assert len(case_rows) == 3
    row = dict(zip(case_headers, case_rows[1]))
    assert row['bucket'] in ('d91_plus', 'd31_60') and row['debt_rial'] == 300000

    pdf = client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers, params=AS_OF)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
    assert '.pdf' in pdf.headers['content-disposition']

    # No debt at an early date still gives valid Excel and PDF.
    early = {'as_of': '2026-07-01T12:00:00+03:30'}
    empty = client.get('/api/reports/receivables-aging', headers=admin_headers, params=early).json()
    assert empty['cases'] == [] and empty['owners'] == [] and empty['totals']['debt_rial'] == 0
    assert client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers, params=early).status_code == 200
    empty_pdf = client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers, params=early)
    assert empty_pdf.status_code == 200 and empty_pdf.content.startswith(b'%PDF-')


def test_aging_report_role_visibility_is_read_only(client, admin_headers):
    old_case, mid_case, _ = seed_debts(client, admin_headers)
    _, accountant = make_accountant(client, admin_headers)

    # Accounting only sees cases that reached accounting status; these are still OPEN.
    accounting = client.get('/api/reports/receivables-aging', headers=accountant, params=AS_OF)
    assert accounting.status_code == 200
    assert accounting.json()['cases'] == []

    # A recorder sees only their own cases.
    created = client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-aging', 'password': 'Recorder-Password-123!', 'full_name': 'ثبت‌کننده سن بدهی',
        'role': 'RECORDER'})
    assert created.status_code == 201, created.text
    token = client.post('/api/auth/login', json={'username': 'recorder-aging', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder_headers = {'Authorization': f'Bearer {token}'}
    recorder_case = make_case(client, recorder_headers, tractor_plate='44-444د44', entry_at='2026-11-01T10:00:00+03:30')
    category = make_category(client, admin_headers, 'هزینه سن بدهی ثبت‌کننده')
    add_expense(client, recorder_headers, recorder_case['id'], category['id'], 120000, '2026-11-02T10:00:00+03:30')
    recorder_report = client.get('/api/reports/receivables-aging', headers=recorder_headers, params=AS_OF).json()
    assert [c['case_id'] for c in recorder_report['cases']] == [recorder_case['id']]
    assert recorder_report['totals']['debt_rial'] == 120000
    assert client.get('/api/reports/receivables-aging/export.xlsx', headers=recorder_headers, params=AS_OF).status_code == 200
    assert client.get('/api/reports/receivables-aging/export.pdf', headers=recorder_headers, params=AS_OF).status_code == 200
    # The report itself changes nothing.
    assert client.get('/api/reports/receivables-aging', headers=admin_headers, params=AS_OF).json()['totals']['debt_rial'] == 720000


def test_aging_report_filters_apply_to_json_excel_and_pdf(client, admin_headers):
    old_case, mid_case, _ = seed_debts(client, admin_headers)
    owner_b = make_owner(client, admin_headers, 'صاحب بار دوم')
    category = make_category(client, admin_headers, 'هزینه سن بدهی فیلتر')
    b_case = make_case(client, admin_headers, tractor_plate='55-555ه55', entry_at='2026-11-20T10:00:00+03:30')
    assert client.patch(f"/api/cases/{b_case['id']}", headers=admin_headers,
                        json={'cargo_owner_id': owner_b['id'], 'version': b_case['version']}).status_code == 200
    add_expense(client, admin_headers, b_case['id'], category['id'], 120000, '2026-11-21T10:00:00+03:30')
    no_owner_case = make_case(client, admin_headers, tractor_plate='66-666و66', entry_at='2026-12-01T10:00:00+03:30')
    add_expense(client, admin_headers, no_owner_case['id'], category['id'], 90000, '2026-12-02T10:00:00+03:30')

    base = client.get('/api/reports/receivables-aging', headers=admin_headers, params=AS_OF).json()
    owner_a_id = next(o['owner_id'] for o in base['owners'] if o['owner_name'] == 'صاحب بار الف')
    assert [(o['id'], o['name']) for o in base['available_owners']] == [
        ('none', 'بدون صاحب بار'), (owner_a_id, 'صاحب بار الف'), (owner_b['id'], 'صاحب بار دوم')]
    assert base['filters'] == {'owner_id': None, 'owner_name': None, 'bucket': None, 'bucket_label': None,
                               'query': None, 'followup_status': None, 'followup_label': None}
    assert base['totals']['case_count'] == 4 and base['totals']['debt_rial'] == 810000
    assert base['owner_totals'] == base['totals']

    def get(**params):
        response = client.get('/api/reports/receivables-aging', headers=admin_headers, params={**AS_OF, **params})
        assert response.status_code == 200, response.text
        return response.json()

    by_owner = get(owner_id=owner_b['id'])
    assert [c['case_id'] for c in by_owner['cases']] == [b_case['id']]
    assert by_owner['totals']['debt_rial'] == 120000
    assert by_owner['filters']['owner_name'] == 'صاحب بار دوم'
    assert len(by_owner['available_owners']) == 3

    no_owner = get(owner_id='none')
    assert [c['case_id'] for c in no_owner['cases']] == [no_owner_case['id']]

    by_bucket = get(bucket='d91_plus')
    assert [c['case_id'] for c in by_bucket['cases']] == [old_case['id']]
    assert by_bucket['totals']['buckets'] == {'d0_30': 0, 'd31_60': 0, 'd61_90': 0, 'd91_plus': 300000}
    assert by_bucket['filters']['bucket_label'] == 'بیش از ۹۰ روز'

    by_plate = get(q='۲۲۲')
    assert [c['case_id'] for c in by_plate['cases']] == [mid_case['id']]
    by_case_number = get(q=mid_case['case_number'])
    assert [c['case_id'] for c in by_case_number['cases']] == [mid_case['id']]
    assert get(q='شماره-ناموجود')['cases'] == []

    combined = get(owner_id=owner_a_id, bucket='d31_60', q='222')
    assert [c['case_id'] for c in combined['cases']] == [mid_case['id']]
    assert combined['totals']['debt_rial'] == 300000

    xlsx = client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers,
                      params={**AS_OF, 'bucket': 'd91_plus'})
    assert xlsx.status_code == 200
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert book['Cases'].max_row == 2
    assert len(list(book['Owners'].iter_rows(min_row=2, values_only=True))) == 2  # one owner + totals row

    pdf = client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers,
                     params={**AS_OF, 'owner_id': owner_b['id'], 'q': '555'})
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')

    assert client.get('/api/reports/receivables-aging', headers=admin_headers,
                      params={**AS_OF, 'bucket': 'bad'}).status_code == 422


def test_aging_followup_status_filter_applies_to_json_excel_and_pdf(client, admin_headers):
    old_case, mid_case, _ = seed_debts(client, admin_headers)
    owner_a = next(o for o in client.get('/api/owners', headers=admin_headers).json() if o['name'] == 'صاحب بار الف')
    owner_b = make_owner(client, admin_headers, 'صاحب بار دوم')
    category = make_category(client, admin_headers, 'هزینه سن بدهی وضعیت پیگیری')
    b_case = make_case(client, admin_headers, tractor_plate='55-555ه55', entry_at='2026-11-20T10:00:00+03:30')
    assert client.patch(f"/api/cases/{b_case['id']}", headers=admin_headers,
                        json={'cargo_owner_id': owner_b['id'], 'version': b_case['version']}).status_code == 200
    add_expense(client, admin_headers, b_case['id'], category['id'], 120000, '2026-11-21T10:00:00+03:30')
    assert client.put(f"/api/reports/receivables-aging/follow-up/{old_case['id']}", headers=admin_headers,
                      json={'status': 'CALLED', 'reminder': 'تماس اول'}).status_code == 200
    assert client.put(f"/api/reports/receivables-aging/follow-up/{mid_case['id']}", headers=admin_headers,
                      json={'status': 'PROMISED', 'promise_date_jalali': '1405/10/15'}).status_code == 200
    assert client.put(f"/api/reports/receivables-aging/owner-follow-up/{owner_a['id']}", headers=admin_headers,
                      json={'status': 'PROMISED', 'reminder': 'قول صاحب بار'}).status_code == 200

    def get(**params):
        response = client.get('/api/reports/receivables-aging', headers=admin_headers, params={**AS_OF, **params})
        assert response.status_code == 200, response.text
        return response.json()

    promised = get(followup_status='PROMISED')
    assert promised['filters']['followup_status'] == 'PROMISED'
    assert promised['filters']['followup_label'] == 'قول پرداخت'
    assert [c['case_id'] for c in promised['cases']] == [mid_case['id']]
    assert [o['owner_id'] for o in promised['owners']] == [owner_a['id']]
    assert promised['owners'][0]['case_count'] == 2 and promised['owners'][0]['debt_rial'] == 600000
    # Owner rows cover all cases under the other filters; case totals count only matching cases.
    assert promised['owner_totals'] == {
        'case_count': 2, 'debt_rial': 600000, 'overdue_rial': 300000,
        'buckets': {'d0_30': 0, 'd31_60': 300000, 'd61_90': 0, 'd91_plus': 300000},
    }
    assert promised['totals'] == {
        'case_count': 1, 'debt_rial': 300000, 'overdue_rial': 0,
        'buckets': {'d0_30': 0, 'd31_60': 300000, 'd61_90': 0, 'd91_plus': 0},
    }

    new_rows = get(followup_status='NEW')
    assert [c['case_id'] for c in new_rows['cases']] == [b_case['id']]
    assert [o['owner_id'] for o in new_rows['owners']] == [owner_b['id']]
    assert new_rows['totals']['debt_rial'] == 120000 and new_rows['owner_totals'] == new_rows['totals']

    called = get(followup_status='CALLED')
    assert [c['case_id'] for c in called['cases']] == [old_case['id']]
    assert called['owners'] == []
    assert called['owner_totals'] == {
        'case_count': 0, 'debt_rial': 0, 'overdue_rial': 0,
        'buckets': {'d0_30': 0, 'd31_60': 0, 'd61_90': 0, 'd91_plus': 0},
    }
    assert called['totals'] == {
        'case_count': 1, 'debt_rial': 300000, 'overdue_rial': 300000,
        'buckets': {'d0_30': 0, 'd31_60': 0, 'd61_90': 0, 'd91_plus': 300000},
    }

    xlsx = client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers,
                      params={**AS_OF, 'followup_status': 'PROMISED'})
    assert xlsx.status_code == 200
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    owner_rows = list(book['Owners'].iter_rows(min_row=2, values_only=True))
    assert [row[0] for row in owner_rows[:-1]] == [owner_a['id']]
    assert owner_rows[-1][2:5] == (2, 600000, 300000)
    case_rows = list(book['Cases'].iter_rows(min_row=2, values_only=True))
    assert [row[0] for row in case_rows] == [mid_case['id']]

    pdf = client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers,
                     params={**AS_OF, 'followup_status': 'PROMISED'})
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
    assert client.get('/api/reports/receivables-aging', headers=admin_headers,
                      params={**AS_OF, 'followup_status': 'BAD'}).status_code == 422
    assert client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers,
                      params={**AS_OF, 'followup_status': 'BAD'}).status_code == 422
    assert client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers,
                      params={**AS_OF, 'followup_status': 'BAD'}).status_code == 422


def test_owner_followup_save_show_and_independent_from_case(client, admin_headers):
    old_case, mid_case, _ = seed_debts(client, admin_headers)
    owner = client.get('/api/owners', headers=admin_headers).json()
    owner_a = next(o for o in owner if o['name'] == 'صاحب بار الف')
    url = f"/api/reports/receivables-aging/owner-follow-up/{owner_a['id']}"
    saved = client.put(url, headers=admin_headers, json={
        'status': 'PROMISED', 'promise_date_jalali': '۱۴۰۵/۱۰/۱۵', 'reminder': 'تماس با صاحب بار'})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {'followup_status': 'PROMISED', 'followup_label': 'قول پرداخت',
                            'promise_date_jalali': '1405/10/15', 'reminder': 'تماس با صاحب بار'}

    # The case-level follow-up of the same owner stays independent.
    case_id = old_case['id']
    assert client.put(f'/api/reports/receivables-aging/follow-up/{case_id}', headers=admin_headers,
                      json={'status': 'CALLED', 'reminder': 'یادآور پرونده'}).status_code == 200

    report = client.get('/api/reports/receivables-aging', headers=admin_headers, params=AS_OF).json()
    owner_row = next(o for o in report['owners'] if o['owner_id'] == owner_a['id'])
    assert (owner_row['followup_status'], owner_row['followup_label'], owner_row['promise_date_jalali'],
            owner_row['reminder']) == ('PROMISED', 'قول پرداخت', '1405/10/15', 'تماس با صاحب بار')
    assert owner_row['debt_rial'] == 600000
    case_row = next(c for c in report['cases'] if c['case_id'] == case_id)
    assert case_row['followup_status'] == 'CALLED' and case_row['reminder'] == 'یادآور پرونده'
    assert case_row['promise_date_jalali'] is None

    xlsx = client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers, params=AS_OF)
    assert xlsx.status_code == 200
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    rows = list(book['Owners'].iter_rows(values_only=True))
    headers = rows[0]
    saved_row = next(dict(zip(headers, row)) for row in rows[1:] if row[headers.index('owner_id')] == owner_a['id'])
    assert (saved_row['followup_label'], saved_row['promise_date_jalali'], saved_row['reminder']) == (
        'قول پرداخت', '1405/10/15', 'تماس با صاحب بار')
    pdf = client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers, params=AS_OF)
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-')

    # An owner without a saved follow-up gets the default status; 'none' works for no-owner rows.
    no_owner = client.put('/api/reports/receivables-aging/owner-follow-up/none', headers=admin_headers,
                          json={'status': 'CALLED'})
    assert no_owner.status_code == 200 and no_owner.json()['followup_label'] == 'پیگیری‌شده'
    assert client.put('/api/reports/receivables-aging/owner-follow-up/unknown-owner', headers=admin_headers,
                      json={'status': 'CALLED'}).status_code == 404
    assert client.put(url, headers=admin_headers, json={'status': 'BAD'}).status_code == 422

    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-owner-followup', 'password': 'Recorder-Password-123!',
        'full_name': 'ثبت‌کننده پیگیری مالک', 'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={
        'username': 'recorder-owner-followup', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    assert client.put(url, headers=recorder, json={'status': 'CALLED'}).status_code == 403
    _, accountant = make_accountant(client, admin_headers)
    assert client.put(url, headers=accountant, json={'status': 'CALLED'}).status_code == 200


def test_receivable_followup_save_and_show_in_exports(client, admin_headers):
    old_case, mid_case, _ = seed_debts(client, admin_headers)
    url = f"/api/reports/receivables-aging/follow-up/{mid_case['id']}"
    saved = client.put(url, headers=admin_headers, json={
        'status': 'promised', 'promise_date_jalali': '۱۴۰۵/۱۰/۱۰', 'reminder': 'تماس با صاحب بار'})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {'followup_status': 'PROMISED', 'followup_label': 'قول پرداخت',
                            'promise_date_jalali': '1405/10/10', 'reminder': 'تماس با صاحب بار'}

    report = client.get('/api/reports/receivables-aging', headers=admin_headers, params=AS_OF).json()
    assert report['followup_statuses'][0] == {'key': 'NEW', 'label': 'در انتظار پیگیری'}
    cases = {c['case_id']: c for c in report['cases']}
    assert (cases[mid_case['id']]['followup_status'], cases[mid_case['id']]['followup_label'],
            cases[mid_case['id']]['promise_date_jalali'], cases[mid_case['id']]['reminder']) == (
        'PROMISED', 'قول پرداخت', '1405/10/10', 'تماس با صاحب بار')
    assert cases[old_case['id']]['followup_status'] == 'NEW' and cases[old_case['id']]['promise_date_jalali'] is None

    xlsx = client.get('/api/reports/receivables-aging/export.xlsx', headers=admin_headers, params=AS_OF)
    assert xlsx.status_code == 200
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    rows = list(book['Cases'].iter_rows(values_only=True))
    headers = rows[0]
    saved_row = next(dict(zip(headers, row)) for row in rows[1:] if row[headers.index('case_id')] == mid_case['id'])
    assert (saved_row['followup_label'], saved_row['promise_date_jalali'], saved_row['reminder']) == (
        'قول پرداخت', '1405/10/10', 'تماس با صاحب بار')

    pdf = client.get('/api/reports/receivables-aging/export.pdf', headers=admin_headers, params=AS_OF)
    assert pdf.status_code == 200 and pdf.content.startswith(b'%PDF-')

    # The saved follow-up stays with the case and updates on a second save.
    again = client.put(url, headers=admin_headers, json={
        'status': 'PAID', 'promise_date_jalali': '', 'reminder': ''})
    assert again.status_code == 200
    assert again.json() == {'followup_status': 'PAID', 'followup_label': 'تسویه‌شده',
                            'promise_date_jalali': None, 'reminder': None}
    assert client.put(url, headers=admin_headers, json={'status': 'BAD'}).status_code == 422
    assert client.put(url, headers=admin_headers, json={
        'status': 'CALLED', 'promise_date_jalali': '1405/13/40'}).status_code == 422
    assert client.put('/api/reports/receivables-aging/follow-up/unknown-case', headers=admin_headers,
                      json={'status': 'CALLED'}).status_code == 404

    # Recorders can read the report but cannot save a follow-up.
    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-followup', 'password': 'Recorder-Password-123!', 'full_name': 'ثبت‌کننده پیگیری',
        'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={'username': 'recorder-followup', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    assert client.get('/api/reports/receivables-aging', headers=recorder, params=AS_OF).status_code == 200
    assert client.put(url, headers=recorder, json={'status': 'CALLED'}).status_code == 403
    _, accountant = make_accountant(client, admin_headers)
    # An open case is not in the accountant's visible range, so its follow-up cannot be changed.
    assert client.put(url, headers=accountant, json={'status': 'CALLED'}).status_code == 404
