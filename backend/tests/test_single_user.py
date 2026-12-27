"""Single-user edition: automatic owner sign-in, owner-as-everything workflow, optional lock, dedicated SQLite."""
import io
import zipfile
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.main import app
from app.models import AuditLog, User
from app.services import single_user
from conftest import make_case

OWNER = 'testadmin'
OWNER_PASSWORD = 'TestAdmin-Password-123!'
LOOPBACK = ('127.0.0.1', 50000)


@pytest.fixture()
def single(monkeypatch):
    """A client acting as the desktop shell: loopback address, single-user mode on."""
    monkeypatch.setattr(settings, 'single_user_mode', True)
    monkeypatch.setattr(settings, 'local_session_token', '')
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    # The lock is on by default (tested on its own below); most tests need the automatic sign-in, so it is
    # switched off here the way the owner would switch it off in «حساب من».
    with SessionLocal() as db:
        single_user.set_lock(db, False)
        db.commit()
    with TestClient(app, client=LOOPBACK) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


def test_app_lock_is_on_by_default_so_every_start_asks_for_the_password(monkeypatch):
    """A fresh install signs nobody in by itself: the owner types the password each time the app opens."""
    monkeypatch.setattr(settings, 'single_user_mode', True)
    monkeypatch.setattr(settings, 'local_session_token', '')
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app, client=LOOPBACK) as c:
        mode = c.get('/api/mode').json()
        assert mode['lock_enabled'] is True and mode['auto_login'] is False
        assert c.post('/api/auth/local-session').status_code == 404
        assert c.post('/api/auth/login', json={'username': OWNER, 'password': OWNER_PASSWORD}).status_code == 200
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def owner_headers(single):
    r = single.post('/api/auth/local-session')
    assert r.status_code == 200, r.text
    return {'Authorization': f"Bearer {r.json()['access_token']}"}


def create_category(client, headers, **overrides):
    data = {'name': 'هزینه آزمایشی', 'expense_type': 'FIXED', 'default_amount_rial': 125000,
            'amount_editable': False, 'requires_attachment': False, 'is_active': True, 'sort_order': 1}
    data.update(overrides)
    r = client.post('/api/categories', json=data, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_multi_user_edition_is_unchanged(client, admin_headers):
    mode = client.get('/api/mode').json()
    assert mode['edition'] == 'multi' and mode['single_user'] is False and mode['auto_login'] is False
    assert client.post('/api/auth/local-session').status_code == 404
    case = make_case(client, admin_headers)
    assert client.post(f"/api/cases/{case['id']}/delete-now", headers=admin_headers, json={'reason': 'آزمایش'}).status_code == 404
    assert client.get('/api/users', headers=admin_headers).status_code == 200


def test_local_session_signs_the_owner_in_without_a_password(single):
    mode = single.get('/api/mode').json()
    assert mode['edition'] == 'single' and mode['auto_login'] is True and mode['lock_enabled'] is False
    assert mode['owner_username'] == OWNER
    r = single.post('/api/auth/local-session')
    assert r.status_code == 200, r.text
    body = r.json()
    assert body['user']['username'] == OWNER and body['user']['role'] == 'ADMIN'
    headers = {'Authorization': f"Bearer {body['access_token']}"}
    assert single.get('/api/auth/me', headers=headers).json()['username'] == OWNER
    refreshed = single.post('/api/auth/refresh', json={'refresh_token': body['refresh_token']})
    assert refreshed.status_code == 200


def test_new_local_session_closes_the_previous_one(single):
    first = single.post('/api/auth/local-session').json()
    second = single.post('/api/auth/local-session').json()
    old = {'Authorization': f"Bearer {first['access_token']}"}
    new = {'Authorization': f"Bearer {second['access_token']}"}
    assert single.get('/api/auth/me', headers=old).status_code == 401
    assert single.get('/api/auth/me', headers=new).status_code == 200


def test_local_session_needs_the_launch_secret_and_a_loopback_caller(monkeypatch, single):
    monkeypatch.setattr(settings, 'local_session_token', 'launch-secret-0123456789')
    assert single.post('/api/auth/local-session').status_code == 403
    assert single.post('/api/auth/local-session', headers={'X-Local-Token': 'wrong'}).status_code == 403
    ok = single.post('/api/auth/local-session', headers={'X-Local-Token': 'launch-secret-0123456789'})
    assert ok.status_code == 200, ok.text
    monkeypatch.setattr(settings, 'local_session_token', '')
    with TestClient(app, client=('203.0.113.9', 4444)) as remote:
        assert remote.post('/api/auth/local-session').status_code == 403


def test_password_login_is_limited_to_the_owner_and_user_admin_is_closed(single, owner_headers):
    with SessionLocal() as db:
        db.add(User(id=str(uuid4()), username='stranger', password_hash=hash_password('Stranger-Pass-123!'),
                    full_name='دیگری', role='ACCOUNTING', is_active=True, user_code='U-0099'))
        db.commit()
    assert single.post('/api/auth/login', json={'username': 'stranger', 'password': 'Stranger-Pass-123!'}).status_code == 401
    assert single.post('/api/auth/login', json={'username': OWNER, 'password': OWNER_PASSWORD}).status_code == 200
    assert single.get('/api/users', headers=owner_headers).status_code == 409
    created = single.post('/api/users', headers=owner_headers, json={'username': 'newbie', 'password': 'Newbie-Pass-12345!',
                                                                       'full_name': 'تازه', 'role': 'RECORDER'})
    assert created.status_code == 409
    assert single.patch('/api/users/whatever', headers=owner_headers, json={'is_active': False}).status_code == 409


def test_owner_does_every_step_alone_from_entry_to_accounting_and_deletion(single, owner_headers):
    h = owner_headers
    case = make_case(single, h, tractor_plate='55ب555-55')
    category = create_category(single, h)
    expense = single.post('/api/expenses', headers=h, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case['id'], 'category_id': category['id'],
        'amount_rial': 125000, 'occurred_at': '2026-11-08T11:00:00+03:30'})
    assert expense.status_code == 201, expense.text
    assert single.post(f"/api/cases/{case['id']}/status", headers=h, json={'version': 1, 'target': 'IN_PROGRESS'}).status_code == 200
    ready = single.post(f"/api/cases/{case['id']}/status", headers=h,
                        json={'version': 2, 'target': 'READY_FOR_ACCOUNTING', 'no_pending_local_operations': True})
    assert ready.status_code == 200, ready.text

    recipients = single.get('/api/accounting/recipients', headers=h).json()
    me = single.get('/api/auth/me', headers=h).json()
    assert [r['id'] for r in recipients] == [me['id']]

    sent = single.post('/api/accounting/export', headers=h,
                       json={'case_ids': [case['id']], 'recipient_id': me['id'], 'tags': ['آذر'], 'notes': 'بسته آزمایشی'})
    assert sent.status_code == 200, sent.text
    assert zipfile.ZipFile(io.BytesIO(sent.content)).namelist()
    batch_id = sent.headers['x-export-batch-id']
    inbox = single.get('/api/accounting/batches', headers=h).json()
    assert [b['id'] for b in inbox] == [batch_id] and inbox[0]['recipient_id'] == me['id']
    assert single.get(f'/api/accounting/batches/{batch_id}/download', headers=h).status_code == 200
    assert single.post('/api/banks', headers=h, json={
        'bank_name': 'ملت', 'account_title': 'حساب اصلی آزمایشی', 'opening_balance_rial': 200000}).status_code == 201
    ack = single.post(f'/api/accounting/batches/{batch_id}/acknowledge', headers=h, json={
        'notes': 'دریافت', 'payments': [{'case_id': case['id'], 'bank_account': 'حساب اصلی آزمایشی'}]})
    assert ack.status_code == 200, ack.text
    closed = single.post(f"/api/cases/{case['id']}/status", headers=h, json={'version': 4, 'target': 'CLOSED'})
    assert closed.status_code == 200, closed.text

    gone = single.post(f"/api/cases/{case['id']}/delete-now", headers=h, json={'reason': 'ثبت تکراری', 'batch_id': batch_id})
    assert gone.status_code == 200 and gone.json()['status'] == 'APPROVED'
    assert single.get(f"/api/cases/{case['id']}", headers=h).status_code == 404
    assert case['id'] in single.get('/api/sync/bootstrap', headers=h).json()['deleted_case_ids']
    with SessionLocal() as db:
        entry = db.scalar(select(AuditLog).where(AuditLog.action == 'DELETE_CASE', AuditLog.entity_id == case['id']))
        assert entry is not None and '"direct": true' in entry.new_value.lower()


def test_direct_delete_removes_an_unfinished_case_and_rejects_a_missing_one(single, owner_headers):
    case = make_case(single, owner_headers, tractor_plate='66ب666-66')
    assert single.post('/api/cases/does-not-exist/delete-now', headers=owner_headers, json={'reason': 'آزمایش'}).status_code == 404
    short = single.post(f"/api/cases/{case['id']}/delete-now", headers=owner_headers, json={'reason': 'x'})
    assert short.status_code == 422
    ok = single.post(f"/api/cases/{case['id']}/delete-now", headers=owner_headers, json={'reason': 'اشتباه ورود'})
    assert ok.status_code == 200
    assert single.get('/api/cases', headers=owner_headers).json() == []


def test_app_lock_switches_automatic_sign_in_off(single, owner_headers):
    h = owner_headers
    # No password rules: even a one-character password is stored and used to sign in.
    changed = single.post('/api/auth/change-password', headers=h,
                          json={'current_password': OWNER_PASSWORD, 'new_password': '1'})
    assert changed.status_code == 200, changed.text
    assert single.put('/api/single-user/lock', headers=h, json={'enabled': True, 'current_password': 'wrong'}).status_code == 400
    on = single.put('/api/single-user/lock', headers=h, json={'enabled': True, 'current_password': '1'})
    assert on.status_code == 200 and on.json()['lock_enabled'] is True and on.json()['auto_login'] is False

    assert single.post('/api/auth/local-session').status_code == 404
    login = single.post('/api/auth/login', json={'username': OWNER, 'password': '1'})
    assert login.status_code == 200
    h2 = {'Authorization': f"Bearer {login.json()['access_token']}"}

    off = single.put('/api/single-user/lock', headers=h2, json={'enabled': False, 'current_password': '1'})
    assert off.status_code == 200 and off.json()['auto_login'] is True
    assert single.post('/api/auth/local-session').status_code == 200


def test_lock_endpoint_is_not_available_in_the_multi_user_edition(client, admin_headers):
    r = client.put('/api/single-user/lock', headers=admin_headers, json={'enabled': True, 'current_password': OWNER_PASSWORD})
    assert r.status_code == 404


def test_owner_is_the_bootstrap_admin_or_else_the_oldest_active_admin(single, monkeypatch):
    with SessionLocal() as db:
        assert single_user.get_owner(db).username == OWNER
        monkeypatch.setattr(settings, 'bootstrap_admin_username', 'missing-name')
        assert single_user.get_owner(db).username == OWNER  # falls back to the only active admin
        db.query(User).update({User.is_active: False})
        db.commit()
        assert single_user.get_owner(db) is None


def test_dedicated_sqlite_database_stays_one_self_contained_file(tmp_path):
    """No WAL side file: the .sqlite3 file alone is a complete copy, and short lock waits do not fail."""
    from sqlalchemy import create_engine
    from app.db.session import install_sqlite_pragmas
    path = tmp_path / 'single.sqlite3'
    local_engine = create_engine(f"sqlite:///{path}")
    install_sqlite_pragmas(local_engine)
    with local_engine.begin() as connection:
        assert connection.execute(text('PRAGMA journal_mode')).scalar().lower() == 'delete'
        assert int(connection.execute(text('PRAGMA busy_timeout')).scalar()) >= 5000
        connection.execute(text('CREATE TABLE t (x INTEGER)'))
        connection.execute(text('INSERT INTO t VALUES (42)'))
    assert not (tmp_path / 'single.sqlite3-wal').exists()
    import sqlite3
    copy = tmp_path / 'copy.sqlite3'
    copy.write_bytes(path.read_bytes())
    assert sqlite3.connect(copy).execute('SELECT x FROM t').fetchone() == (42,)


def test_sqlite_pragmas_switch_an_existing_wal_database_back_to_delete(tmp_path):
    """A copied/previously WAL file becomes one self-contained file on the next connection."""
    import sqlite3
    from sqlalchemy import create_engine
    from app.db.session import install_sqlite_pragmas
    path = tmp_path / 'was-wal.sqlite3'
    raw = sqlite3.connect(path)
    raw.execute('PRAGMA journal_mode=WAL')
    raw.execute('CREATE TABLE t (x INTEGER)')
    raw.execute('INSERT INTO t VALUES (7)')
    raw.commit()
    raw.close()
    local_engine = create_engine(f"sqlite:///{path}")
    install_sqlite_pragmas(local_engine)
    try:
        with local_engine.begin() as connection:
            assert connection.execute(text('PRAGMA journal_mode')).scalar().lower() == 'delete'
            assert connection.execute(text('SELECT x FROM t')).scalar() == 7
        assert not (tmp_path / 'was-wal.sqlite3-wal').exists()
    finally:
        local_engine.dispose()


def test_case_list_always_includes_unfinished_trailers_and_caps_only_finished_ones(single, owner_headers, monkeypatch):
    """The list is read straight from the database: an old unfinished trailer must never fall off it."""
    from app.models import TruckCase
    monkeypatch.setattr(single_user, 'FINISHED_CASES_IN_LIST', 2)
    ids = [make_case(single, owner_headers, tractor_plate=f'1{n}ب111-11')['id'] for n in range(5)]
    with SessionLocal() as db:
        for n, case_id in enumerate(ids):
            case = db.get(TruckCase, case_id)
            case.entry_at = case.entry_at.replace(year=2020 + n)   # ids[0] is the oldest
            case.status = 'OPEN' if n == 0 else 'CLOSED'
        db.commit()
    listed = {c['id'] for c in single.get('/api/sync/bootstrap', headers=owner_headers).json()['cases']}
    assert ids[0] in listed                      # oldest, but still unfinished
    assert {ids[3], ids[4]} <= listed            # the two most recent finished ones
    assert ids[1] not in listed and ids[2] not in listed


def test_ui_call_sequence_saves_straight_to_the_database_without_any_sync(single, owner_headers):
    """The single-user screens write with plain API calls and re-read the database; nothing is queued or synced."""
    h = owner_headers
    driver_id, owner_id, case_id = str(uuid4()), str(uuid4()), str(uuid4())
    assert single.post('/api/drivers', headers=h, json={'id': driver_id, 'full_name': 'راننده نمونه', 'mobile': '09120000000'}).status_code == 201
    assert single.post('/api/owners', headers=h, json={'id': owner_id, 'name': 'صاحب بار نمونه', 'mobile': ''}).status_code == 201
    created = single.post('/api/cases', headers=h, json={
        'id': case_id, 'tractor_plate': '77ب777-77', 'driver_id': driver_id, 'cargo_owner_id': owner_id,
        'entry_at': '2026-12-01T09:00:00+03:30', 'declaration_number': None, 'cargo_description': None, 'notes': None})
    assert created.status_code == 201, created.text
    assert created.json()['id'] == case_id

    category = create_category(single, h, expense_type='VARIABLE', default_amount_rial=None, amount_editable=True)
    expense = single.post('/api/expenses', headers=h, json={
        'client_uuid': str(uuid4()), 'truck_case_id': case_id, 'category_id': category['id'], 'amount_rial': 900000,
        'occurred_at': '2026-12-01T10:00:00+03:30', 'description': None})
    assert expense.status_code == 201, expense.text
    receipt = single.post(f'/api/cases/{case_id}/attachments', headers=h, data={'expense_id': expense.json()['id']},
                          files={'file': ('receipt.png', io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'receipt'), 'image/png')})
    assert receipt.status_code == 201, receipt.text

    # The screen reads everything back from the database in one call.
    data = single.get('/api/sync/bootstrap', headers=h).json()
    assert [c['id'] for c in data['cases']] == [case_id]
    assert [(x['id'], x['amount_rial']) for x in data['expenses']] == [(expense.json()['id'], 900000)]
    assert [a['expense_id'] for a in data['attachments']] == [expense.json()['id']]
    assert [d['id'] for d in data['drivers']] == [driver_id] and [o['id'] for o in data['owners']] == [owner_id]

    # Status change with the version read just before; then an inline expense edit and delete.
    fresh = single.get(f'/api/cases/{case_id}', headers=h).json()
    moved = single.post(f'/api/cases/{case_id}/status', headers=h, json={'version': fresh['version'], 'target': 'IN_PROGRESS', 'note': None, 'no_pending_local_operations': True})
    assert moved.status_code == 200, moved.text
    edited = single.patch(f"/api/expenses/{expense.json()['id']}", headers=h, json={'amount_rial': 950000, 'description': 'اصلاح', 'version': expense.json().get('version', 1)})
    assert edited.status_code == 200, edited.text
    assert single.get('/api/sync/bootstrap', headers=h).json()['expenses'][0]['amount_rial'] == 950000
    assert single.delete(f"/api/expenses/{expense.json()['id']}", headers=h).status_code in (200, 204)
    assert single.get('/api/sync/bootstrap', headers=h).json()['expenses'] == []
