from datetime import timedelta

from app.models import utcnow
from app.services.backup import auto_backup_due


def test_backup_settings_save_and_run_to_folder(client, admin_headers, tmp_path):
    folder = str(tmp_path / 'bk')
    r = client.put('/api/settings/backup', headers=admin_headers,
                   json={'auto_enabled': True, 'interval_hours': 12, 'keep_count': 2, 'folder': folder, 'include_documents': False})
    assert r.status_code == 200, r.text
    assert r.json()['settings']['interval_hours'] == 12
    for _ in range(3):
        assert client.post('/api/admin/backups/run', headers=admin_headers).status_code == 200
    listed = client.get('/api/settings/backup', headers=admin_headers).json()['backups']
    assert len(listed) <= 2  # keep_count prunes older backups


def test_auto_backup_due_respects_interval():
    now = utcnow()
    assert not auto_backup_due({'auto_enabled': False}, now)
    assert auto_backup_due({'auto_enabled': True, 'last_auto_at': None}, now)
    recent = {'auto_enabled': True, 'interval_hours': 24, 'last_auto_at': (now - timedelta(hours=2)).isoformat()}
    assert not auto_backup_due(recent, now)
    old = {**recent, 'last_auto_at': (now - timedelta(hours=25)).isoformat()}
    assert auto_backup_due(old, now)


def test_backup_settings_admin_only(client, admin_headers):
    assert client.get('/api/settings/backup').status_code in (401, 403)


def test_client_error_is_listed_for_admin(client, admin_headers):
    r = client.post('/api/errors/client', headers=admin_headers, json={'message': 'boom', 'path': '/cases'})
    assert r.status_code == 200 and len(r.json()['ref']) == 8
    rows = client.get('/api/admin/errors', headers=admin_headers).json()
    assert rows[0]['message'] == 'boom' and rows[0]['user'] == 'testadmin'
