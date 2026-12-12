from unittest.mock import patch


def test_diagnostics_requires_admin(client):
    assert client.get('/api/admin/diagnostics').status_code in (401, 403)


def test_diagnostics_reports_checks(client, admin_headers):
    r = client.get('/api/admin/diagnostics', headers=admin_headers)
    assert r.status_code == 200
    keys = {c['key'] for c in r.json()['checks']}
    assert {'database', 'uploads', 'log', 'ai'} <= keys


def test_ai_diagnose_needs_token_then_forwards(client, admin_headers, tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, 'ai_settings_file', str(tmp_path / 'ai.json'))
    monkeypatch.setattr(settings, 'ai_diagnose_token', '')
    r = client.post('/api/admin/ai-diagnose', json={'log': 'boom'}, headers=admin_headers)
    assert r.status_code == 400
    assert client.post('/api/admin/ai-settings', json={'token': 'secret-token-123'}, headers=admin_headers).status_code == 200
    with patch('app.api.diagnostics._call_ai', return_value={'cause': 'c', 'steps': ['a'], 'severity': 'low'}) as call:
        r = client.post('/api/admin/ai-diagnose', json={'log': 'boom'}, headers=admin_headers)
    assert r.status_code == 200 and r.json()['steps'] == ['a']
    assert call.call_args.args[2] == 'secret-token-123'
