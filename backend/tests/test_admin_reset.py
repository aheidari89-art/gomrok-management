import os, subprocess, sys, textwrap

def test_admin_reset_restores_default_password(tmp_path):
    db = tmp_path / "t.sqlite3"
    code = textwrap.dedent("""
        from fastapi.testclient import TestClient
        from app.main import app
        with TestClient(app) as c:
            r = c.post('/api/auth/login', data={'username':'admin','password':'admin'})
            if r.status_code == 422:
                r = c.post('/api/auth/login', json={'username':'admin','password':'admin'})
            print(r.status_code)
    """)
    base = {**os.environ, "DATABASE_URL": f"sqlite:///{db}", "ENVIRONMENT": "development", "BOOTSTRAP_ADMIN_PASSWORD": "admin", "BOOTSTRAP_ADMIN_USERNAME": "admin"}
    from sqlalchemy import create_engine, text
    subprocess.run([sys.executable, "-c", code], env={**base, "BOOTSTRAP_ADMIN_PASSWORD": "OldRandom-123456"}, check=True, capture_output=True)
    out = subprocess.run([sys.executable, "-c", code], env={**base, "BOOTSTRAP_ADMIN_RESET": "false"}, capture_output=True, text=True)
    assert out.stdout.strip().endswith("401")
    out = subprocess.run([sys.executable, "-c", code], env={**base, "BOOTSTRAP_ADMIN_RESET": "true"}, capture_output=True, text=True)
    assert out.stdout.strip().endswith("200"), out.stderr[-500:]
