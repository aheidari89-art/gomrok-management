import os
import tempfile
from pathlib import Path

# tempfile.gettempdir() keeps the suite working on Windows, where a literal /tmp is D:\tmp and may not exist.
TEST_ROOT = Path(tempfile.gettempdir())
TEST_ROOT.mkdir(parents=True, exist_ok=True)
TEST_DB = TEST_ROOT / 'gomrok_test_suite.sqlite3'
os.environ['DATABASE_URL'] = f'sqlite:///{TEST_DB.as_posix()}'
os.environ['ENVIRONMENT'] = 'test'
os.environ['UPLOAD_DIR'] = str(TEST_ROOT / 'gomrok_test_uploads')
os.environ['EXPORT_DIR'] = str(TEST_ROOT / 'gomrok_test_exports')
os.environ['SYSTEMS_DIR'] = str(TEST_ROOT / 'gomrok_test_systems')
os.environ['ACCOUNTING_INBOX_DIR'] = str(TEST_ROOT / 'gomrok_test_accounting_inbox')
os.environ['SERVICE_LOG_FILE'] = str(TEST_ROOT / 'gomrok_test_backend.log')
os.environ['AI_SETTINGS_FILE'] = str(TEST_ROOT / 'gomrok_test_ai_settings.json')
os.environ['JWT_SECRET_KEY'] = 'TEST_ONLY_SECRET_KEY_WITH_MORE_THAN_32_CHARACTERS'
# Keep the per-IP limiters out of the way of the suite; their own tests set a small limit.
os.environ['RATE_LIMIT_PER_MINUTE'] = '100000'
os.environ['HEAVY_RATE_LIMIT_PER_MINUTE'] = '100000'
# Tests do not need a live Redis; RedisRateLimiter tests use an in-memory fake client.
os.environ['REDIS_URL'] = ''
os.environ['BOOTSTRAP_ADMIN_USERNAME'] = 'testadmin'
os.environ['BOOTSTRAP_ADMIN_PASSWORD'] = 'TestAdmin-Password-123!'

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.db.base import Base
from app.db.session import engine


@pytest.fixture()
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def admin_headers(client):
    response = client.post('/api/auth/login', json={'username': 'testadmin', 'password': 'TestAdmin-Password-123!'})
    assert response.status_code == 200, response.text
    return {'Authorization': f"Bearer {response.json()['access_token']}"}


def make_case(client, headers, **overrides):
    payload = {'tractor_plate': '42-649س65', 'entry_at': '2026-11-08T10:00:00+03:30', 'declaration_number': 'DEC-TEST-1'}
    payload.update(overrides)
    response = client.post('/api/cases', json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


ACCOUNTANT_PASSWORD = 'ReadOnly-Account-123!'


def make_accountant(client, headers, username='accounting-readonly', full_name='حسابداری تست'):
    """Create (or reuse) an ACCOUNTING user and return (user_id, auth headers)."""
    users = client.get('/api/users', headers=headers).json()
    found = next((u for u in users if u['username'] == username), None)
    if not found:
        r = client.post('/api/users', headers=headers, json={'username': username, 'password': ACCOUNTANT_PASSWORD,
                                                            'full_name': full_name, 'role': 'ACCOUNTING'})
        assert r.status_code == 201, r.text
        found = r.json()
    token = client.post('/api/auth/login', json={'username': username, 'password': ACCOUNTANT_PASSWORD}).json()['access_token']
    return found['id'], {'Authorization': f'Bearer {token}'}


def export_body(client, headers, case_ids, username='accounting-readonly', tags=None):
    recipient_id, _ = make_accountant(client, headers, username)
    return {'case_ids': case_ids, 'recipient_id': recipient_id, 'tags': tags or []}


def make_png(marker='image'):
    """Return a real PNG whose tEXt metadata makes different markers produce different bytes."""
    import io
    from PIL import Image, PngImagePlugin
    buffer = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text('marker', str(marker))
    Image.new('RGB', (8, 8), (len(str(marker)) % 255, 120, 60)).save(buffer, format='PNG', pnginfo=info)
    return buffer.getvalue()


def make_pdf(marker='document'):
    """Return a real one-page PDF with the marker in its title and body."""
    import io
    from reportlab.pdfgen import canvas
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(200, 100), invariant=1)
    pdf.setTitle(str(marker))
    pdf.drawString(10, 50, str(marker)[:80] or 'document')
    pdf.save()
    return buffer.getvalue()
