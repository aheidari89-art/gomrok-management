import time


def test_sync_bootstrap_incremental_returns_only_changed_rows(client, admin_headers):
    first = client.post('/api/cases', headers=admin_headers, json={
        'tractor_plate': '11-111ب11', 'entry_at': '2026-11-01T10:00:00+03:30', 'notes': 'first'}).json()
    full = client.get('/api/sync/bootstrap', headers=admin_headers).json()
    assert full['incremental'] is False and full['server_time']
    assert any(c['id'] == first['id'] for c in full['cases'])
    cursor = full['server_time']
    time.sleep(0.02)
    second = client.post('/api/cases', headers=admin_headers, json={
        'tractor_plate': '22-222ب22', 'entry_at': '2026-11-02T10:00:00+03:30', 'notes': 'second'}).json()
    delta = client.get('/api/sync/bootstrap', headers=admin_headers, params={'since': cursor}).json()
    assert delta['incremental'] is True
    assert [c['id'] for c in delta['cases']] == [second['id']]
    assert delta['server_time'] > cursor

    time.sleep(0.02)
    category = client.post('/api/categories', headers=admin_headers, json={
        'name': 'هزینه تست سرعت', 'expense_type': 'VARIABLE'}).json()
    expense_resp = client.post('/api/expenses', headers=admin_headers, json={
        'client_uuid': 'perf-expense-1', 'truck_case_id': first['id'], 'category_id': category['id'],
        'amount_rial': 120000, 'occurred_at': '2026-11-03T10:00:00+03:30'})
    assert expense_resp.status_code == 201, expense_resp.text
    expense = expense_resp.json()
    delta2 = client.get('/api/sync/bootstrap', headers=admin_headers, params={'since': delta['server_time']}).json()
    assert [c['id'] for c in delta2['cases']] == [first['id']]
    assert any(e['id'] == expense['id'] for e in delta2['expenses'])
    assert delta2['cases'][0]['total_expenses_rial'] == 120000


def test_api_responses_are_gzipped(client, admin_headers):
    case = client.post('/api/cases', headers=admin_headers, json={
        'tractor_plate': '33-333ب33', 'entry_at': '2026-11-01T10:00:00+03:30',
        'notes': 'long note ' * 100}).json()
    assert case['id']
    r = client.get('/api/sync/bootstrap', headers={**admin_headers, 'Accept-Encoding': 'gzip'})
    assert r.status_code == 200
    assert r.headers.get('content-encoding') == 'gzip'
    assert r.json()['cases']


def test_dashboard_cache_is_cleared_after_a_write(client, admin_headers):
    anchor = '2026-11-20T10:00:00+03:30'
    before = client.get('/api/reports/dashboard', headers=admin_headers, params={'anchor': anchor}).json()
    again = client.get('/api/reports/dashboard', headers=admin_headers, params={'anchor': anchor}).json()
    assert again == before
    client.post('/api/cases', headers=admin_headers, json={
        'tractor_plate': '44-444ب44', 'entry_at': anchor})
    after = client.get('/api/reports/dashboard', headers=admin_headers, params={'anchor': anchor}).json()
    assert after['cards']['case_count']['value'] == before['cards']['case_count']['value'] + 1
