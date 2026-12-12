import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("DATABASE_URL", "sqlite:///tmp_openapi_gomrok.sqlite3")
os.environ.setdefault("JWT_SECRET_KEY", "TEST_ONLY_SECRET_KEY_WITH_MORE_THAN_32_CHARACTERS")
os.environ.setdefault("UPLOAD_DIR", str(ROOT / "backend" / "var" / "uploads"))
os.environ.setdefault("EXPORT_DIR", str(ROOT / "backend" / "var" / "exports"))

from app.main import app

spec = app.openapi()
print(json.dumps(spec, indent=2, ensure_ascii=False, sort_keys=False))