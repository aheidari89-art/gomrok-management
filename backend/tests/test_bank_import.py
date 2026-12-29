"""Bank statement import: Excel, CSV and text PDF preview, duplicate check and save."""
from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from reportlab.pdfgen import canvas

from conftest import make_accountant

ACCOUNT = 'حساب ایمپورت'


def setup_account(client, headers):
    response = client.post('/api/banks', headers=headers, json={
        'bank_name': 'بانک ایمپورت', 'account_title': ACCOUNT, 'opening_balance_rial': 0, 'is_active': True})
    assert response.status_code == 201, response.text
    return response.json()


def preview(client, headers, account, filename, content):
    return client.post('/api/bank-lines/import/preview', headers=headers, data={'bank_account': account},
                       files={'file': (filename, content, 'application/octet-stream')})


def excel_bytes(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Statement'
    for row in rows:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def pdf_bytes(lines):
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(600, 400))
    pdf.setFont('Helvetica', 10)
    y = 370
    for line in lines:
        pdf.drawString(30, y, line)
        y -= 18
    pdf.save()
    return output.getvalue()


def commit_rows(preview_data):
    return [{key: row[key] for key in ('occurred_at', 'description', 'reference', 'title', 'debit_rial', 'credit_rial')}
            for row in preview_data['rows'] if row['valid']]


def test_bank_import_excel_preview_commit_and_duplicates(client, admin_headers):
    setup_account(client, admin_headers)
    content = excel_bytes([
        ['صورتحساب بانکی'],
        ['تاریخ', 'شرح', 'پیگیری', 'برداشت', 'واریز'],
        [datetime(2026, 12, 1, 10, 30), 'واریز مشتری', 'REF-EX-1', None, 1500000],
        ['۱۴۰۵/۰۹/۱۱', 'پرداخت هزینه', 'REF-EX-2', '500,000', None],
        ['1405/09/12', 'ردیف نامعتبر', 'REF-EX-3', 'بدون مبلغ', None],
        ['جمع', '', '', '', ''],
    ])
    response = preview(client, admin_headers, ACCOUNT, 'statement.xlsx', content)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['format'] == 'xlsx' and data['file_name'] == 'statement.xlsx' and data['bank_account'] == ACCOUNT
    assert (data['total_count'], data['valid_count'], data['duplicate_count'], data['error_count']) == (3, 2, 0, 1)
    first, second, bad = data['rows']
    assert (first['occurred_at_jalali'], first['time']) == ('1405/09/10', '10:30')
    assert (first['debit_rial'], first['credit_rial'], first['description'], first['reference']) == (
        0, 1500000, 'واریز مشتری', 'REF-EX-1')
    assert first['valid'] is True and first['duplicate'] is False and first['error'] is None
    assert (second['occurred_at_jalali'], second['debit_rial'], second['credit_rial']) == ('1405/09/11', 500000, 0)
    assert (second['description'], second['reference'], second['valid']) == ('پرداخت هزینه', 'REF-EX-2', True)
    assert bad['occurred_at_jalali'] == '1405/09/12' and bad['valid'] is False and bad['error']

    saved = client.post('/api/bank-lines/import', headers=admin_headers, json={
        'bank_account': ACCOUNT, 'file_name': data['file_name'], 'rows': commit_rows(data)})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {'bank_account': ACCOUNT, 'imported_count': 2, 'duplicate_count': 0}
    lines = client.get('/api/bank-lines', headers=admin_headers, params={'bank_account': ACCOUNT}).json()
    assert len(lines) == 2
    by_ref = {line['reference']: line for line in lines}
    assert (by_ref['REF-EX-1']['credit_rial'], by_ref['REF-EX-1']['debit_rial'],
            by_ref['REF-EX-1']['description']) == (1500000, 0, 'واریز مشتری')
    assert (by_ref['REF-EX-2']['debit_rial'], by_ref['REF-EX-2']['credit_rial']) == (500000, 0)

    # Importing the same file again marks the saved rows as duplicates.
    again = preview(client, admin_headers, ACCOUNT, 'statement.xlsx', content).json()
    assert (again['valid_count'], again['duplicate_count'], again['error_count']) == (0, 2, 1)
    assert all(row['duplicate'] for row in again['rows'] if row['error'] is None)
    duplicate_rows = [{key: row[key] for key in ('occurred_at', 'description', 'reference', 'title', 'debit_rial', 'credit_rial')}
                      for row in again['rows'] if row['error'] is None]
    again_saved = client.post('/api/bank-lines/import', headers=admin_headers, json={
        'bank_account': ACCOUNT, 'rows': duplicate_rows})
    assert again_saved.status_code == 200, again_saved.text
    assert again_saved.json() == {'bank_account': ACCOUNT, 'imported_count': 0, 'duplicate_count': 2}

    assert preview(client, admin_headers, 'حساب ناموجود', 'a.csv', b'x,y\n').status_code == 422
    assert preview(client, admin_headers, ACCOUNT, 'statement.txt', b'text').status_code == 415
    assert preview(client, admin_headers, ACCOUNT, 'statement.xlsx', b'not excel').status_code == 415
    assert preview(client, admin_headers, ACCOUNT, 'statement.csv', b'').status_code == 422
    assert client.post('/api/bank-lines/import', headers=admin_headers, json={
        'bank_account': ACCOUNT, 'rows': [{'occurred_at': '2026-12-01T10:00:00+03:30', 'debit_rial': 0, 'credit_rial': 0}]
    }).status_code == 422


def test_bank_import_csv_amount_direction_and_encoding(client, admin_headers):
    setup_account(client, admin_headers)
    content = ('\ufeffتاریخ;شرح;مبلغ;نوع;پیگیری\n'
               '1405/09/13;واریز نقدی;۲٬۵۰۰٬۰۰۰;واریز;CSV-1\n'
               '1405/09/14;خرید تجهیزات;۱٬۲۰۰٬۰۰۰;برداشت;CSV-2\n').encode('utf-8')
    data = preview(client, admin_headers, ACCOUNT, 'statement.csv', content).json()
    assert data['format'] == 'csv'
    assert (data['total_count'], data['valid_count'], data['error_count']) == (2, 2, 0)
    assert (data['rows'][0]['credit_rial'], data['rows'][0]['debit_rial']) == (2500000, 0)
    assert (data['rows'][0]['description'], data['rows'][0]['reference']) == ('واریز نقدی', 'CSV-1')
    assert (data['rows'][1]['debit_rial'], data['rows'][1]['credit_rial']) == (1200000, 0)
    assert data['rows'][1]['description'] == 'خرید تجهیزات'

    saved = client.post('/api/bank-lines/import', headers=admin_headers, json={
        'bank_account': ACCOUNT, 'file_name': 'statement.csv', 'rows': commit_rows(data)})
    assert saved.status_code == 200 and saved.json()['imported_count'] == 2
    lines = client.get('/api/bank-lines', headers=admin_headers, params={'bank_account': ACCOUNT}).json()
    assert {(line['reference'], line['debit_rial'], line['credit_rial']) for line in lines} == {
        ('CSV-1', 0, 2500000), ('CSV-2', 1200000, 0)}

    # Persian Windows CSV files (cp1256) are decoded too.
    legacy = 'تاريخ;شرح;برداشت;واريز\n1405/09/15;واريز قديمي;;300000\n'.encode('cp1256')
    legacy_preview = preview(client, admin_headers, ACCOUNT, 'legacy.csv', legacy)
    assert legacy_preview.status_code == 200, legacy_preview.text
    assert legacy_preview.json()['valid_count'] == 1
    assert legacy_preview.json()['rows'][0]['credit_rial'] == 300000
    assert preview(client, admin_headers, ACCOUNT, 'bad.csv', b'name,value\nA,1\n').status_code == 422


def test_bank_import_text_pdf_preview_commit_and_empty_pdf(client, admin_headers):
    setup_account(client, admin_headers)
    content = pdf_bytes([
        'Bank statement',
        'Date Description Reference Debit Credit Balance',
        '1405/09/10 deposit customer REF-PDF-1 100,000 600,000',
        '1405/09/11 withdrawal cost REF-PDF-2 40,000 560,000',
    ])
    response = preview(client, admin_headers, ACCOUNT, 'statement.pdf', content)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['format'] == 'pdf'
    assert (data['valid_count'], data['duplicate_count'], data['error_count']) == (2, 0, 0)
    first, second = data['rows']
    assert (first['occurred_at_jalali'], first['debit_rial'], first['credit_rial']) == ('1405/09/10', 0, 100000)
    assert second['occurred_at_jalali'] == '1405/09/11'
    assert (second['debit_rial'], second['credit_rial']) == (40000, 0)
    assert (first['reference'], second['reference']) == ('REF-PDF-1', 'REF-PDF-2')

    saved = client.post('/api/bank-lines/import', headers=admin_headers, json={
        'bank_account': ACCOUNT, 'file_name': 'statement.pdf', 'rows': commit_rows(data)})
    assert saved.status_code == 200 and saved.json()['imported_count'] == 2
    lines = client.get('/api/bank-lines', headers=admin_headers, params={'bank_account': ACCOUNT}).json()
    assert {(line['reference'], line['debit_rial'], line['credit_rial']) for line in lines} == {
        ('REF-PDF-1', 0, 100000), ('REF-PDF-2', 40000, 0)}

    empty_pdf = pdf_bytes([''])
    empty_response = preview(client, admin_headers, ACCOUNT, 'empty.pdf', empty_pdf)
    assert empty_response.status_code == 422
    assert preview(client, admin_headers, ACCOUNT, 'broken.pdf', b'%PDF-not-valid').status_code == 422


def test_bank_import_permissions_for_recorder_and_accountant(client, admin_headers):
    setup_account(client, admin_headers)
    content = ('تاریخ,شرح,برداشت,واریز\n1405/09/20,واریز,1000,\n').encode('utf-8')
    client.post('/api/users', headers=admin_headers, json={
        'username': 'recorder-bank-import', 'password': 'Recorder-Password-123!',
        'full_name': 'ثبت‌کننده ایمپورت', 'role': 'RECORDER'})
    token = client.post('/api/auth/login', json={
        'username': 'recorder-bank-import', 'password': 'Recorder-Password-123!'}).json()['access_token']
    recorder = {'Authorization': f'Bearer {token}'}
    assert preview(client, recorder, ACCOUNT, 'statement.csv', content).status_code == 403
    assert client.post('/api/bank-lines/import', headers=recorder, json={
        'bank_account': ACCOUNT, 'rows': [{'occurred_at': '2026-12-01T10:00:00+03:30',
                                           'debit_rial': 0, 'credit_rial': 1000}]}).status_code == 403

    _, accountant = make_accountant(client, admin_headers)
    assert preview(client, accountant, ACCOUNT, 'statement.csv', content).status_code == 200
