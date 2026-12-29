"""Case breakdown report: grouping by cargo type/owner/driver/plate, search, Excel and PDF."""
from io import BytesIO
from uuid import uuid4

import openpyxl
from conftest import make_accountant, make_case


def make_owner(client, headers, name):
    response = client.post('/api/owners', headers=headers, json={'name': name})
    assert response.status_code == 201, response.text
    return response.json()


def make_driver(client, headers, name):
    response = client.post('/api/drivers', headers=headers, json={'full_name': name})
    assert response.status_code == 201, response.text
    return response.json()


def make_category(client, headers, name):
    response = client.post('/api/categories', headers=headers, json={
        'name': name, 'expense_type': 'FIXED', 'default_amount_rial': 100000, 'amount_editable': True,
        'requires_attachment': False, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def add_expense(client, headers, case_id, category_id, amount):
    response = client.post('/api/expenses', headers=headers, json={
        'truck_case_id': case_id, 'category_id': category_id, 'amount_rial': amount,
        'occurred_at': '2026-11-10T10:00:00+03:30', 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def add_receipt(client, headers, case_id, amount):
    response = client.post('/api/receipts', headers=headers, json={
        'truck_case_id': case_id, 'amount_rial': amount, 'receipt_type': 'CASH',
        'occurred_at': '2026-11-15T10:00:00+03:30', 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text
    return response.json()


def seed_breakdown(client, headers):
    owner_a = make_owner(client, headers, 'صاحب بار الف')
    owner_b = make_owner(client, headers, 'صاحب بار ب')
    driver_1 = make_driver(client, headers, 'راننده یک')
    driver_2 = make_driver(client, headers, 'راننده دو')
    category = make_category(client, headers, 'هزینه تفکیکی')
    case_1 = make_case(client, headers, tractor_plate='71-111الف71', entry_at='2026-11-08T10:00:00+03:30',
                       declaration_number='DEC-BD-1', cargo_type='مواد غذایی',
                       cargo_owner_id=owner_a['id'], driver_id=driver_1['id'])
    case_2 = make_case(client, headers, tractor_plate='71-111الف71', entry_at='2026-11-09T10:00:00+03:30',
                       declaration_number='DEC-BD-2', cargo_type='مواد غذایی',
                       cargo_owner_id=owner_a['id'], driver_id=driver_2['id'])
    case_3 = make_case(client, headers, tractor_plate='72-222ب72', entry_at='2026-11-10T10:00:00+03:30',
                       declaration_number='DEC-BD-3', cargo_type='قطعات', cargo_owner_id=owner_b['id'])
    case_4 = make_case(client, headers, tractor_plate='73-333ج73', entry_at='2026-11-11T10:00:00+03:30',
                       declaration_number='DEC-BD-4')
    add_expense(client, headers, case_1['id'], category['id'], 100000)
    add_expense(client, headers, case_1['id'], category['id'], 50000)
    add_receipt(client, headers, case_1['id'], 200000)
    add_expense(client, headers, case_2['id'], category['id'], 100000)
    add_receipt(client, headers, case_2['id'], 50000)
    add_expense(client, headers, case_3['id'], category['id'], 80000)
    add_receipt(client, headers, case_3['id'], 80000)
    add_expense(client, headers, case_4['id'], category['id'], 40000)
    return case_1, case_2, case_3, case_4


def test_case_breakdown_groups_totals_and_query(client, admin_headers):
    seed_breakdown(client, admin_headers)
    response = client.get('/api/reports/case-breakdown', headers=admin_headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data['dimension'], data['dimension_label']) == ('cargo_type', 'نوع محموله')
    assert [item['key'] for item in data['dimensions']] == [
        'cargo_type', 'cargo_owner', 'driver_name', 'tractor_plate']
    assert data['filters'] == {'q': ''}
    assert data['range_label'] == 'همه تاریخ‌ها'
    assert [group['label'] for group in data['groups']] == ['مواد غذایی', 'قطعات', 'بدون نوع محموله']
    cargo = {group['label']: group for group in data['groups']}
    assert cargo['مواد غذایی'] == {
        'label': 'مواد غذایی', 'case_count': 2, 'expenses_rial': 250000, 'receipts_rial': 250000,
        'balance_rial': 0, 'avg_expense_rial': 125000}
    assert cargo['قطعات'] == {
        'label': 'قطعات', 'case_count': 1, 'expenses_rial': 80000, 'receipts_rial': 80000,
        'balance_rial': 0, 'avg_expense_rial': 80000}
    assert cargo['بدون نوع محموله'] == {
        'label': 'بدون نوع محموله', 'case_count': 1, 'expenses_rial': 40000, 'receipts_rial': 0,
        'balance_rial': -40000, 'avg_expense_rial': 40000}
    assert data['totals'] == {
        'group_count': 3, 'case_count': 4, 'expenses_rial': 370000, 'receipts_rial': 330000,
        'balance_rial': -40000, 'avg_expense_rial': 92500}

    owners = {group['label']: group for group in client.get(
        '/api/reports/case-breakdown', headers=admin_headers, params={'dimension': 'cargo_owner'}).json()['groups']}
    assert (owners['صاحب بار الف']['case_count'], owners['صاحب بار الف']['balance_rial']) == (2, 0)
    assert owners['صاحب بار الف']['avg_expense_rial'] == 125000
    assert (owners['صاحب بار ب']['case_count'], owners['صاحب بار ب']['expenses_rial']) == (1, 80000)
    assert owners['بدون صاحب بار']['balance_rial'] == -40000

    drivers_report = client.get('/api/reports/case-breakdown', headers=admin_headers,
                                params={'dimension': 'driver_name'}).json()
    assert drivers_report['dimension_label'] == 'راننده'
    drivers = {group['label']: group for group in drivers_report['groups']}
    assert (drivers['راننده یک']['expenses_rial'], drivers['راننده یک']['receipts_rial'],
            drivers['راننده یک']['balance_rial']) == (150000, 200000, 50000)
    assert (drivers['راننده دو']['balance_rial'], drivers['راننده دو']['avg_expense_rial']) == (-50000, 100000)
    assert (drivers['بدون راننده']['case_count'], drivers['بدون راننده']['expenses_rial'],
            drivers['بدون راننده']['receipts_rial'], drivers['بدون راننده']['avg_expense_rial']) == (
        2, 120000, 80000, 60000)
    assert drivers_report['totals']['balance_rial'] == -40000

    plates = {group['label']: group for group in client.get(
        '/api/reports/case-breakdown', headers=admin_headers, params={'dimension': 'tractor_plate'}).json()['groups']}
    assert (plates['71-111الف71']['case_count'], plates['71-111الف71']['expenses_rial'],
            plates['71-111الف71']['avg_expense_rial']) == (2, 250000, 125000)
    assert (plates['72-222ب72']['balance_rial'], plates['73-333ج73']['balance_rial']) == (0, -40000)

    filtered = client.get('/api/reports/case-breakdown', headers=admin_headers,
                          params={'dimension': 'cargo_type', 'q': 'قطعات'}).json()
    assert [group['label'] for group in filtered['groups']] == ['قطعات']
    assert filtered['filters'] == {'q': 'قطعات'}
    assert filtered['totals'] == {
        'group_count': 1, 'case_count': 1, 'expenses_rial': 80000, 'receipts_rial': 80000,
        'balance_rial': 0, 'avg_expense_rial': 80000}

    # Arabic yeh in the search matches the Persian yeh in the stored label.
    arabic = client.get('/api/reports/case-breakdown', headers=admin_headers,
                        params={'dimension': 'cargo_type', 'q': 'مواد غذايي'}).json()
    assert [group['label'] for group in arabic['groups']] == ['مواد غذایی']

    driver_query = client.get('/api/reports/case-breakdown', headers=admin_headers,
                              params={'dimension': 'driver_name', 'q': 'راننده یک'}).json()
    assert [group['label'] for group in driver_query['groups']] == ['راننده یک']

    ranged = client.get('/api/reports/case-breakdown', headers=admin_headers, params={
        'dimension': 'cargo_type', 'from_date': '2026-11-08T00:00:00+03:30',
        'to_date': '2026-11-09T23:59:59+03:30'}).json()
    assert ranged['range_label'] == 'از 1405/08/17 تا 1405/08/18'
    assert [group['label'] for group in ranged['groups']] == ['مواد غذایی']
    assert ranged['totals']['case_count'] == 2
    assert ranged['totals']['expenses_rial'] == 250000 and ranged['totals']['receipts_rial'] == 250000

    empty = client.get('/api/reports/case-breakdown', headers=admin_headers,
                       params={'q': 'ناموجود'}).json()
    assert empty['groups'] == [] and empty['totals'] == {
        'group_count': 0, 'case_count': 0, 'expenses_rial': 0, 'receipts_rial': 0,
        'balance_rial': 0, 'avg_expense_rial': 0}
    assert client.get('/api/reports/case-breakdown', headers=admin_headers,
                      params={'dimension': 'bad'}).status_code == 422


def test_case_breakdown_excel_pdf_and_roles(client, admin_headers):
    seed_breakdown(client, admin_headers)
    xlsx = client.get('/api/reports/case-breakdown/export.xlsx', headers=admin_headers)
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    assert 'Gomrok-case-breakdown-' in xlsx.headers['content-disposition']
    assert '.xlsx' in xlsx.headers['content-disposition']
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert book.sheetnames == ['cargo_type', 'cargo_owner', 'driver_name', 'tractor_plate']
    for name in book.sheetnames:
        rows = list(book[name].iter_rows(values_only=True))
        assert rows[0] == (name, 'case_count', 'expenses_rial', 'receipts_rial', 'balance_rial', 'avg_expense_rial')
        assert rows[-1][0] == 'جمع'
    cargo_rows = list(book['cargo_type'].iter_rows(values_only=True))
    assert len(cargo_rows) == 5  # header + 3 groups + totals row
    assert cargo_rows[-1][1:] == (4, 370000, 330000, -40000, 92500)
    assert list(book['driver_name'].iter_rows(values_only=True))[-1][1:] == (4, 370000, 330000, -40000, 92500)

    filtered_xlsx = client.get('/api/reports/case-breakdown/export.xlsx', headers=admin_headers,
                               params={'dimension': 'driver_name', 'q': 'قطعات'})
    assert filtered_xlsx.status_code == 200
    filtered_book = openpyxl.load_workbook(BytesIO(filtered_xlsx.content))
    assert list(filtered_book['cargo_type'].iter_rows(values_only=True))[-1][1:] == (1, 80000, 80000, 0, 80000)
    assert filtered_book['cargo_owner'].max_row == 2  # header + zero totals row

    ranged_xlsx = client.get('/api/reports/case-breakdown/export.xlsx', headers=admin_headers, params={
        'from_date': '2026-11-08T00:00:00+03:30', 'to_date': '2026-11-09T23:59:59+03:30'})
    assert ranged_xlsx.status_code == 200
    ranged_book = openpyxl.load_workbook(BytesIO(ranged_xlsx.content))
    ranged_cargo = list(ranged_book['cargo_type'].iter_rows(values_only=True))
    assert [row[0] for row in ranged_cargo[1:-1]] == ['مواد غذایی']
    assert ranged_cargo[-1][1:] == (2, 250000, 250000, 0, 125000)
    ranged_owners = list(ranged_book['cargo_owner'].iter_rows(values_only=True))
    assert [row[0] for row in ranged_owners[1:-1]] == ['صاحب بار الف']

    pdf = client.get('/api/reports/case-breakdown/export.pdf', headers=admin_headers,
                     params={'dimension': 'driver_name', 'q': 'راننده',
                             'from_date': '2026-11-08T00:00:00+03:30',
                             'to_date': '2026-11-12T23:59:59+03:30'})
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
    assert pdf.headers['content-type'].startswith('application/pdf')
    assert 'Gomrok-case-breakdown-' in pdf.headers['content-disposition'] and '.pdf' in pdf.headers['content-disposition']
    empty_pdf = client.get('/api/reports/case-breakdown/export.pdf', headers=admin_headers,
                           params={'dimension': 'cargo_owner', 'q': 'ناموجود'})
    assert empty_pdf.status_code == 200 and empty_pdf.content.startswith(b'%PDF-')

    # Accounting sees only cases at READY_FOR_ACCOUNTING or later; these seeded cases are OPEN.
    _, accountant = make_accountant(client, admin_headers)
    acc = client.get('/api/reports/case-breakdown', headers=accountant)
    assert acc.status_code == 200
    assert acc.json()['groups'] == [] and acc.json()['totals']['case_count'] == 0
    acc_xlsx = client.get('/api/reports/case-breakdown/export.xlsx', headers=accountant)
    assert acc_xlsx.status_code == 200
    assert openpyxl.load_workbook(BytesIO(acc_xlsx.content))['cargo_type'].max_row == 2

    # A recorder sees only their own cases.
    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-breakdown', 'password': 'Recorder-Password-123!',
        'full_name': 'ثبت‌کننده تفکیکی', 'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={
        'username': 'recorder-breakdown', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    own_case = make_case(client, recorder, tractor_plate='75-555ه75', entry_at='2026-11-12T10:00:00+03:30',
                         declaration_number='DEC-BD-R', cargo_type='بار ثبت‌کننده')
    category = make_category(client, admin_headers, 'هزینه ثبت‌کننده تفکیکی')
    add_expense(client, recorder, own_case['id'], category['id'], 40000)
    recorder_data = client.get('/api/reports/case-breakdown', headers=recorder).json()
    assert recorder_data['groups'] == [{
        'label': 'بار ثبت‌کننده', 'case_count': 1, 'expenses_rial': 40000, 'receipts_rial': 0,
        'balance_rial': -40000, 'avg_expense_rial': 40000}]
    assert recorder_data['totals'] == {
        'group_count': 1, 'case_count': 1, 'expenses_rial': 40000, 'receipts_rial': 0,
        'balance_rial': -40000, 'avg_expense_rial': 40000}
