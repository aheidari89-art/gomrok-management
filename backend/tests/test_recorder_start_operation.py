"""A RECORDER may start only their own OPEN case (OPEN -> IN_PROGRESS)."""
from conftest import make_case

RECORDER_PASSWORD = 'Recorder-Password-123!'


def make_recorder(client, admin_headers, username='recorder-test'):
    r = client.post('/api/users', headers=admin_headers, json={
        'username': username, 'password': RECORDER_PASSWORD, 'full_name': 'ثبت‌کننده تست', 'role': 'RECORDER'})
    assert r.status_code == 201, r.text
    token = client.post('/api/auth/login', json={'username': username, 'password': RECORDER_PASSWORD}).json()['access_token']
    return {'Authorization': f'Bearer {token}'}


def set_status(client, headers, case, target):
    """Move a case to a status with the admin, so the test can set up any state."""
    current = client.get(f"/api/cases/{case['id']}", headers=headers).json()
    r = client.post(f"/api/cases/{case['id']}/status", headers=headers, json={'version': current['version'], 'target': target})
    assert r.status_code == 200, r.text
    return r.json()


def start(client, headers, case_id, version):
    return client.post(f'/api/cases/{case_id}/status', headers=headers, json={'version': version, 'target': 'IN_PROGRESS'})


def test_recorder_starts_own_open_case(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    case = make_case(client, recorder)
    r = start(client, recorder, case['id'], case['version'])
    assert r.status_code == 200, r.text
    assert r.json()['status'] == 'IN_PROGRESS'


def test_recorder_cannot_start_other_users_open_case(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    case = make_case(client, admin_headers)
    r = start(client, recorder, case['id'], case['version'])
    # The app hides cases a user cannot see, so the answer is 404 (not found), not 403.
    assert r.status_code == 404, r.text
    assert client.get(f"/api/cases/{case['id']}", headers=recorder).status_code == 404


def test_recorder_cannot_start_own_case_that_is_not_open(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    case = make_case(client, recorder)
    in_progress = set_status(client, admin_headers, case, 'IN_PROGRESS')
    # Own case, but already IN_PROGRESS: the target is not allowed for RECORDER from this status.
    r = client.post(f'/api/cases/{case["id"]}/status', headers=recorder,
                    json={'version': in_progress['version'], 'target': 'OPEN'})
    assert r.status_code == 403, r.text


def test_recorder_cannot_use_other_target_on_own_open_case(client, admin_headers):
    recorder = make_recorder(client, admin_headers)
    case = make_case(client, recorder)
    r = client.post(f'/api/cases/{case["id"]}/status', headers=recorder,
                    json={'version': case['version'], 'target': 'READY_FOR_ACCOUNTING'})
    assert r.status_code == 403, r.text
