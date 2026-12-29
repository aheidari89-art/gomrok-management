"""Dashboard: period cards, comparison with the previous month/year and 12-month trend."""
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import openpyxl
from conftest import make_accountant, make_case
from app.services.jalali import gregorian_to_jalali, jalali_to_gregorian


ANCHOR = {'anchor': '2026-12-25T12:00:00+03:30'}  # 1405/10/04


def make_owner(client, headers, name):
    response = client.post('/api/owners', headers=headers, json={'name': name})
    assert response.status_code == 201, response.text
    return response.json()


def make_category(client, headers, name='هزینه داشبورد'):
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


def add_receipt(client, headers, case_id, amount, occurred_at):
    response = client.post('/api/receipts', headers=headers, json={
        'truck_case_id': case_id, 'amount_rial': amount, 'receipt_type': 'CASH',
        'occurred_at': occurred_at, 'client_uuid': str(uuid4())})
    assert response.status_code == 201, response.text


def seed_dashboard(client, headers):
    owner = make_owner(client, headers, 'صاحب بار داشبورد')
    category = make_category(client, headers)
    dey_case = make_case(client, headers, tractor_plate='81-111الف81', entry_at='2026-12-23T10:00:00+03:30')
    azar_case = make_case(client, headers, tractor_plate='82-222ب82', entry_at='2026-12-05T10:00:00+03:30')
    aban_case = make_case(client, headers, tractor_plate='83-333ج83', entry_at='2026-11-05T10:00:00+03:30')
    for case in (dey_case, azar_case, aban_case):
        assert client.patch(f"/api/cases/{case['id']}", headers=headers,
                            json={'cargo_owner_id': owner['id'], 'version': case['version']}).status_code == 200
    # Current month (Dey 1405): one case, 100000 expenses, 200000 receipts.
    add_expense(client, headers, dey_case['id'], category['id'], 100000, '2026-12-23T11:00:00+03:30')
    add_receipt(client, headers, dey_case['id'], 200000, '2026-12-24T11:00:00+03:30')
    # Previous month (Azar 1405): one case, 50000 expenses, 40000 receipts.
    add_expense(client, headers, azar_case['id'], category['id'], 50000, '2026-12-05T11:00:00+03:30')
    add_receipt(client, headers, azar_case['id'], 40000, '2026-12-06T11:00:00+03:30')
    # Two months ago (Aban 1405): one case and one receipt.
    add_receipt(client, headers, aban_case['id'], 40000, '2026-11-05T11:00:00+03:30')
    return dey_case, azar_case, aban_case


def test_jalali_conversion_roundtrip():
    for jy, jm, jd, gy, gm, gd in ((1405, 10, 4, 2026, 12, 25), (1405, 9, 14, 2026, 12, 5),
                                    (1405, 8, 14, 2026, 11, 5), (1404, 12, 29, 2026, 3, 20)):
        assert gregorian_to_jalali(gy, gm, gd) == (jy, jm, jd)
        assert jalali_to_gregorian(jy, jm, jd) == (gy, gm, gd)


def test_dashboard_month_cards_comparison_and_trend(client, admin_headers):
    dey_case, azar_case, _ = seed_dashboard(client, admin_headers)
    response = client.get('/api/reports/dashboard', headers=admin_headers, params=ANCHOR)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['period'] == 'month'
    assert data['anchor_jalali'] == '1405/10/04'
    assert data['current'] == {'label': 'دی 1405', 'from_jalali': '1405/10/01', 'to_jalali': '1405/10/30'}
    assert data['previous'] == {'label': 'آذر 1405', 'from_jalali': '1405/09/01', 'to_jalali': '1405/09/30'}

    cards = data['cards']
    assert cards['case_count'] == {'value': 1, 'previous': 1, 'delta_percent': 0.0}
    assert cards['expenses_rial'] == {'value': 100000, 'previous': 50000, 'delta_percent': 100.0}
    assert cards['receipts_rial'] == {'value': 200000, 'previous': 40000, 'delta_percent': 400.0}
    assert cards['balance_rial'] == {'value': 100000, 'previous': -10000, 'delta_percent': 1100.0}
    # Open debt is current total, without comparison.
    assert cards['open_debt_rial'] == {'value': 10000, 'previous': None, 'delta_percent': None}

    trend = data['trend']
    assert len(trend) == 12
    assert trend[0]['key'] == '1404/11' and trend[-1]['key'] == '1405/10'
    by_key = {item['key']: item for item in trend}
    assert by_key['1405/10'] == {'key': '1405/10', 'label': 'دی 1405', 'case_count': 1,
                                 'expenses_rial': 100000, 'receipts_rial': 200000}
    assert by_key['1405/09']['label'] == 'آذر 1405'
    assert (by_key['1405/09']['case_count'], by_key['1405/09']['expenses_rial'],
            by_key['1405/09']['receipts_rial']) == (1, 50000, 40000)
    assert (by_key['1405/08']['case_count'], by_key['1405/08']['expenses_rial'],
            by_key['1405/08']['receipts_rial']) == (1, 0, 40000)
    assert by_key['1405/07']['expenses_rial'] == 0


def test_dashboard_year_comparison_and_roles(client, admin_headers):
    dey_case, _, _ = seed_dashboard(client, admin_headers)
    # Previous year (1404) data early in the year, outside the 12-month trend window.
    old_case = make_case(client, admin_headers, tractor_plate='85-555ه85', entry_at='2025-05-01T10:00:00+03:30')
    category = make_category(client, admin_headers, 'هزینه داشبورد سال قبل')
    add_expense(client, admin_headers, old_case['id'], category['id'], 70000, '2025-05-02T10:00:00+03:30')
    add_receipt(client, admin_headers, old_case['id'], 110000, '2025-05-03T10:00:00+03:30')
    yearly = client.get('/api/reports/dashboard', headers=admin_headers,
                        params={**ANCHOR, 'period': 'year'}).json()
    assert yearly['current']['label'] == 'سال 1405'
    assert yearly['previous']['label'] == 'سال 1404'
    assert yearly['cards']['case_count'] == {'value': 3, 'previous': 1, 'delta_percent': 200.0}
    assert yearly['cards']['expenses_rial'] == {'value': 150000, 'previous': 70000, 'delta_percent': 114.3}
    assert yearly['cards']['receipts_rial'] == {'value': 280000, 'previous': 110000, 'delta_percent': 154.5}
    assert yearly['cards']['balance_rial'] == {'value': 130000, 'previous': 40000, 'delta_percent': 225.0}
    assert len(yearly['trend']) == 12 and yearly['trend'][-1]['key'] == '1405/10'

    # Accounting only sees cases that reached accounting status; these are OPEN.
    _, accountant = make_accountant(client, admin_headers)
    accounting = client.get('/api/reports/dashboard', headers=accountant, params=ANCHOR).json()
    assert accounting['cards']['case_count']['value'] == 0
    assert accounting['cards']['open_debt_rial']['value'] == 0

    # A recorder sees only their own cases.
    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-dashboard', 'password': 'Recorder-Password-123!', 'full_name': 'ثبت‌کننده داشبورد',
        'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={
        'username': 'recorder-dashboard', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    own_case = make_case(client, recorder, tractor_plate='84-444د84', entry_at='2026-12-24T10:00:00+03:30')
    category = make_category(client, admin_headers, 'هزینه داشبورد ثبت‌کننده')
    add_expense(client, recorder, own_case['id'], category['id'], 30000, '2026-12-24T11:00:00+03:30')
    recorder_data = client.get('/api/reports/dashboard', headers=recorder, params=ANCHOR).json()
    assert recorder_data['cards']['case_count']['value'] == 1
    assert recorder_data['cards']['expenses_rial']['value'] == 30000
    assert recorder_data['cards']['open_debt_rial']['value'] == 30000

    assert client.get('/api/reports/dashboard', headers=admin_headers,
                      params={'anchor': 'به‌هم‌ریخته'}).status_code == 422


def test_dashboard_excel_and_pdf_exports(client, admin_headers):
    seed_dashboard(client, admin_headers)
    xlsx = client.get('/api/reports/dashboard/export.xlsx', headers=admin_headers, params=ANCHOR)
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers['content-type'].startswith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    assert 'Gomrok-dashboard-' in xlsx.headers['content-disposition']
    book = openpyxl.load_workbook(BytesIO(xlsx.content))
    assert book.sheetnames == ['Cards', 'Periods', 'Trend']

    card_rows = list(book['Cards'].iter_rows(values_only=True))
    assert card_rows[0] == ('key', 'label', 'current_period', 'current_value', 'previous_period', 'previous_value', 'delta_percent')
    cards = {row[0]: dict(zip(card_rows[0], row)) for row in card_rows[1:]}
    assert (cards['case_count']['current_period'], cards['case_count']['current_value'],
            cards['case_count']['previous_period'], cards['case_count']['previous_value'],
            cards['case_count']['delta_percent']) == ('دی 1405', 1, 'آذر 1405', 1, 0)
    assert (cards['expenses_rial']['current_value'], cards['expenses_rial']['previous_value'],
            cards['expenses_rial']['delta_percent']) == (100000, 50000, 100)
    assert (cards['receipts_rial']['current_value'], cards['receipts_rial']['previous_value'],
            cards['receipts_rial']['delta_percent']) == (200000, 40000, 400)
    assert (cards['balance_rial']['current_value'], cards['balance_rial']['previous_value'],
            cards['balance_rial']['delta_percent']) == (100000, -10000, 1100)
    assert (cards['open_debt_rial']['current_value'], cards['open_debt_rial']['previous_period'],
            cards['open_debt_rial']['previous_value'], cards['open_debt_rial']['delta_percent']) == (10000, None, None, None)

    period_rows = list(book['Periods'].iter_rows(values_only=True))
    assert period_rows[0] == ('role', 'period', 'label', 'from_jalali', 'to_jalali', 'anchor_jalali')
    assert period_rows[1] == ('current', 'month', 'دی 1405', '1405/10/01', '1405/10/30', '1405/10/04')
    assert period_rows[2] == ('previous', 'month', 'آذر 1405', '1405/09/01', '1405/09/30', '1405/10/04')

    trend_rows = list(book['Trend'].iter_rows(values_only=True))
    assert trend_rows[0] == ('key', 'label', 'case_count', 'expenses_rial', 'receipts_rial')
    assert len(trend_rows) == 13
    assert trend_rows[1][0] == '1404/11' and trend_rows[-1] == ('1405/10', 'دی 1405', 1, 100000, 200000)
    with ZipFile(BytesIO(xlsx.content)) as archive:
        charts = [name for name in archive.namelist() if name.startswith('xl/charts/chart') and name.endswith('.xml')]
        assert len(charts) == 1
        chart_xml = archive.read(charts[0]).decode('utf-8')
        assert 'barChart' in chart_xml
        assert 'نمودار روند' in chart_xml

    pdf = client.get('/api/reports/dashboard/export.pdf', headers=admin_headers, params=ANCHOR)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers['content-type'].startswith('application/pdf')
    assert pdf.content.startswith(b'%PDF-') and pdf.content.rstrip().endswith(b'%%EOF') and len(pdf.content) > 3000
    assert 'Gomrok-dashboard-' in pdf.headers['content-disposition']

    yearly = client.get('/api/reports/dashboard/export.xlsx', headers=admin_headers, params={**ANCHOR, 'period': 'year'})
    assert yearly.status_code == 200
    yearly_book = openpyxl.load_workbook(BytesIO(yearly.content))
    yearly_rows = list(yearly_book['Cards'].iter_rows(values_only=True))
    yearly_cards = {row[0]: dict(zip(yearly_rows[0], row)) for row in yearly_rows[1:]}
    assert yearly_cards['case_count']['current_period'] == 'سال 1405'
    assert yearly_cards['case_count']['previous_period'] == 'سال 1404'
    assert yearly_cards['case_count']['current_value'] == 3 and yearly_cards['case_count']['previous_value'] == 0
    assert yearly_cards['case_count']['delta_percent'] is None

    _, accountant = make_accountant(client, admin_headers)
    accountant_xlsx = client.get('/api/reports/dashboard/export.xlsx', headers=accountant, params=ANCHOR)
    assert accountant_xlsx.status_code == 200
    acc_rows = list(openpyxl.load_workbook(BytesIO(accountant_xlsx.content))['Cards'].iter_rows(values_only=True))
    acc_cards = {row[0]: dict(zip(acc_rows[0], row)) for row in acc_rows[1:]}
    assert acc_cards['case_count']['current_value'] == 0 and acc_cards['open_debt_rial']['current_value'] == 0
    assert client.get('/api/reports/dashboard/export.pdf', headers=accountant, params=ANCHOR).status_code == 200

    assert client.get('/api/reports/dashboard/export.xlsx', headers=admin_headers,
                      params={'anchor': 'به‌هم‌ریخته'}).status_code == 422
    assert client.get('/api/reports/dashboard/export.pdf', headers=admin_headers,
                      params={'anchor': 'به‌هم‌ریخته'}).status_code == 422
