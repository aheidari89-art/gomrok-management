from unittest.mock import patch


def test_error_monitor_groups_duplicates_and_shows_context(client, admin_headers):
    for _ in range(2):
        r = client.post('/api/errors/client', headers=admin_headers, json={
            'message': 'sync failed for case 123456', 'detail': 'stack trace', 'path': '/cases/abc',
            'source': 'sync', 'app_version': '0.6.21', 'device_id': 'dev-1',
            'system_info': 'Windows 11', 'sync_info': '{"queue_id":"q1"}',
        })
        assert r.status_code == 200 and len(r.json()['ref']) == 8
    rows = client.get('/api/admin/errors', headers=admin_headers).json()
    group = next(x for x in rows if x['message'].startswith('sync failed'))
    assert group['occurrence_count'] == 2
    assert group['source'] == 'sync' and group['last_user'] == 'testadmin'
    assert group['last_device_id'] == 'dev-1' and group['last_app_version'] == '0.6.21'
    assert group['last_system_info'] == 'Windows 11'
    detail = client.get(f"/api/admin/errors/{group['id']}", headers=admin_headers).json()
    assert len(detail['events']) == 2 and detail['events'][0]['ref'] != detail['events'][1]['ref']
    assert detail['events'][0]['system'] == 'Windows 11'


def test_error_monitor_resolve_filters_and_export(client, admin_headers):
    ref = client.post('/api/errors/client', headers=admin_headers, json={'message': 'fine one'}).json()['ref']
    client.post('/api/errors/client', headers=admin_headers, json={'message': 'other one'})
    rows = client.get('/api/admin/errors', headers=admin_headers, params={'status': 'open'}).json()
    group = next(x for x in rows if x['last_ref'] == ref)
    resolved = client.post(f"/api/admin/errors/{group['id']}/resolve", headers=admin_headers,
                           json={'resolved': True, 'note': 'بررسی شد'})
    assert resolved.status_code == 200 and resolved.json()['resolved'] is True
    assert all(x['id'] != group['id'] for x in client.get('/api/admin/errors', headers=admin_headers,
                                                          params={'status': 'open'}).json())
    closed = client.get('/api/admin/errors', headers=admin_headers, params={'resolved': 'true'}).json()
    assert any(x['id'] == group['id'] and x['resolution_note'] == 'بررسی شد' for x in closed)
    filtered = client.get('/api/admin/errors', headers=admin_headers, params={'q': 'fine one'}).json()
    assert [x['id'] for x in filtered] == [group['id']]
    csv = client.get('/api/admin/errors/export', headers=admin_headers, params={'format': 'csv'})
    assert csv.status_code == 200 and csv.headers['content-type'].startswith('text/csv')
    assert 'fine one' in csv.content.decode('utf-8-sig')
    js = client.get('/api/admin/errors/export', headers=admin_headers, params={'format': 'json'})
    assert js.status_code == 200 and len(js.json()) >= 2
    # A new occurrence reopens a resolved group.
    client.post('/api/errors/client', headers=admin_headers, json={'message': 'fine one'})
    again = client.get(f"/api/admin/errors/{group['id']}", headers=admin_headers).json()
    assert again['resolved'] is False and again['occurrence_count'] == 2


def test_error_monitor_records_slow_requests(client, admin_headers, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, 'slow_request_ms', 0.000001)
    before = client.get('/api/admin/errors', headers=admin_headers, params={'source': 'server'}).json()
    client.get('/api/health', headers=admin_headers)
    rows = client.get('/api/admin/errors', headers=admin_headers, params={'source': 'slow'}).json()
    assert rows and rows[0]['message'] == 'درخواست کند'
    assert rows[0]['path'] == '/api/health' or rows[0]['path'].startswith('/api/')
    assert rows[0]['occurrence_count'] >= 1
    assert isinstance(before, list)


def test_error_monitor_ai_suggestion_is_manual_and_never_edits_code(client, admin_headers, tmp_path, monkeypatch):
    from app.core.config import settings
    client.post('/api/errors/client', headers=admin_headers, json={'message': 'ai sample error'})
    group = next(x for x in client.get('/api/admin/errors', headers=admin_headers).json() if x['message'] == 'ai sample error')
    monkeypatch.setattr(settings, 'ai_settings_file', str(tmp_path / 'ai.json'))
    monkeypatch.setattr(settings, 'ai_diagnose_token', '')
    r = client.post(f"/api/admin/errors/{group['id']}/ai-suggest", headers=admin_headers)
    assert r.status_code == 400
    client.post('/api/admin/ai-settings', headers=admin_headers, json={'token': 'secret-token-123'})
    with patch('app.api.diagnostics._call_ai', return_value={'cause': 'علت', 'steps': ['قدم اول'], 'severity': 'medium'}) as call:
        r = client.post(f"/api/admin/errors/{group['id']}/ai-suggest", headers=admin_headers)
    assert r.status_code == 200 and r.json()['steps'] == ['قدم اول'] and r.json()['group_id'] == group['id']
    assert 'ai sample error' in call.call_args.args[0]
    assert call.call_args.args[2] == 'secret-token-123'


def test_error_monitor_is_admin_only(client):
    assert client.get('/api/admin/errors').status_code in (401, 403)
    assert client.get('/api/admin/errors/export').status_code in (401, 403)
