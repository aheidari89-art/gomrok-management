"""Recorder case report: date range, case selection, Excel and PDF with the full expense list."""
from io import BytesIO
from uuid import uuid4

import openpyxl
from conftest import make_case

RECORDER_PASSWORD = 'Recorder-Password-123!'


def make_recorder(client, admin_headers, username='recorder-report'):
    r = client.post('/api/users', headers=admin_headers, json={
        'username': username, 'password': RECORDER_PASSWORD, 'full_name': 'ثبت‌کننده گزارش', 'role': 'RECORDER'})
    assert r.status_code == 201, r.text
    token = client.post('/api/auth/login', json={'username': username, 'password': RECORDER_PASSWORD}).json()['access_token']
    return {'Authorization': f'Bearer {token}'}


def make_category(client, admin_headers, name, expense_type='FIXED', amount=125000):
    data = {'name': name, 'expense_type': expense_type, 'default_amount_rial': amount,
            'amount_editable': expense_type == 'VARIABLE', 'requires_attachment': False,
            'is_active': True, 'sort_order': 1}
    r = client.post('/api/categories', headers=admin_headers, json=data)
    assert r.status_code == 201, r.text
    return r.json()


def add_expense(client, headers, case, category, amount, description=''):
    r = client.post('/api/expenses', headers=headers, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': amount, 'occurred_at': '2026-11-10T11:00:00+03:30', 'description': description})
    assert r.status_code == 201, r.text
    return r.json()


def test_recorder_case_report_date_range_selection_excel_and_pdf(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    other_recorder = make_recorder(client, admin_headers, 'recorder-report-2')
    fixed = make_category(client, admin_headers, 'حقوق گمرکی گزارش')
    variable = make_category(client, admin_headers, 'حمل گزارش', 'VARIABLE', None)

    in_range = make_case(client, recorder, tractor_plate='11-111ب11', entry_at='2026-11-10T10:00:00+03:30',
                         declaration_number='DEC-REPORT-IN')
    out_range = make_case(client, recorder, tractor_plate='22-222ب22', entry_at='2026-10-01T10:00:00+03:30')
    other_case = make_case(client, other_recorder, tractor_plate='33-333ب33', entry_at='2026-11-12T10:00:00+03:30')
    add_expense(client, recorder, in_range, fixed, 125000)
    add_expense(client, recorder, in_range, variable, 500000, 'هزینه متغیر گزارش')
    add_expense(client, recorder, out_range, fixed, 125000)
    add_expense(client, other_recorder, other_case, fixed, 125000)

    params = {'from_date': '2026-11-01T00:00:00+03:30', 'to_date': '2026-11-30T23:59:59+03:30'}
    report = client.get('/api/reports/cases', headers=recorder, params=params)
    assert report.status_code == 200, report.text
    rows = report.json()
    assert [row['id'] for row in rows] == [in_range['id']]
    assert rows[0]['expense_count'] == 2 and rows[0]['total_expenses_rial'] == 625000
    assert {e['category_name'] for e in rows[0]['expenses']} == {'حقوق گمرکی گزارش', 'حمل گزارش'}
    assert any(e['description'] == 'هزینه متغیر گزارش' for e in rows[0]['expenses'])

    # Selecting explicit ids never exposes another recorder's case.
    picked = client.get('/api/reports/cases', headers=recorder,
                        params={'case_ids': f"{out_range['id']},{other_case['id']}"})
    assert picked.status_code == 200 and [row['id'] for row in picked.json()] == [out_range['id']]

    xlsx = client.get('/api/reports/export.xlsx', headers=recorder,
                      params={'report_type': 'cases', 'case_ids': f"{in_range['id']},{out_range['id']}"})
    assert xlsx.status_code == 200
    assert xlsx.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    workbook = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert workbook.sheetnames == ['Trucks', 'Expenses']
    cases_sheet = workbook['Trucks']
    headers = [cell.value for cell in cases_sheet[1]]
    case_ids = {row[headers.index('case_id')].value for row in cases_sheet.iter_rows(min_row=2)}
    assert case_ids == {in_range['id'], out_range['id']}
    expense_sheet = workbook['Expenses']
    expense_headers = [cell.value for cell in expense_sheet[1]]
    expenses = list(expense_sheet.iter_rows(min_row=2, values_only=True))
    assert len(expenses) == 3
    amounts = [row[expense_headers.index('amount_rial')] for row in expenses]
    assert sorted(amounts) == [125000, 125000, 500000]
    descriptions = [row[expense_headers.index('description')] for row in expenses]
    assert 'هزینه متغیر گزارش' in descriptions
    assert all(row[expense_headers.index('case_id')] in {in_range['id'], out_range['id']} for row in expenses)

    # Another recorder's case alone produces no data.
    only_other = client.get('/api/reports/export.xlsx', headers=recorder,
                            params={'report_type': 'cases', 'case_ids': other_case['id']})
    other_book = openpyxl.load_workbook(BytesIO(only_other.content))
    assert other_book['Trucks'].max_row == 1 and other_book['Expenses'].max_row == 1

    pdf = client.get('/api/reports/export.pdf', headers=recorder,
                     params={**params, 'case_ids': in_range['id']})
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers['content-type'].startswith('application/pdf')
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF')
    assert len(pdf.content) > 5000
    assert '.pdf' in pdf.headers['content-disposition']
    assert client.get('/api/reports/export.pdf', headers=recorder,
                      params={'case_ids': other_case['id']}).status_code == 404
    all_in_range = client.get('/api/reports/export.pdf', headers=recorder, params=params)
    assert all_in_range.status_code == 200 and all_in_range.content.startswith(b'%PDF-')
