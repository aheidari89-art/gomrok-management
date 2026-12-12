"""Admin diagnostics: service health, service log and AI-assisted error analysis."""
from __future__ import annotations
import json
import os
import platform
import sys
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import require_roles
from app.db.session import get_db
from app.models import User

router = APIRouter(prefix="/admin")
admin_only = require_roles("ADMIN")


def _ai_token() -> str:
    try:
        data = json.loads(Path(settings.ai_settings_file).read_text("utf-8"))
        if data.get("token"):
            return str(data["token"])
    except (OSError, ValueError):
        pass
    return settings.ai_diagnose_token


def _writable(folder: str) -> bool:
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        probe = Path(folder) / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        return True
    except OSError:
        return False


@router.get("/diagnostics")
def diagnostics(db: Session = Depends(get_db), user: User = Depends(admin_only)):
    checks = []
    try:
        db.execute(text("SELECT 1"))
        checks.append({"key": "database", "ok": True, "detail": "اتصال دیتابیس برقرار است"})
    except Exception as exc:  # noqa: BLE001 - reported to the admin
        checks.append({"key": "database", "ok": False, "detail": f"دیتابیس در دسترس نیست: {type(exc).__name__}"})
    checks.append({"key": "uploads", "ok": _writable(settings.upload_dir), "detail": f"پوشه اسناد: {Path(settings.upload_dir).resolve()}"})
    checks.append({"key": "exports", "ok": _writable(settings.export_dir), "detail": f"پوشه خروجی: {Path(settings.export_dir).resolve()}"})
    log = Path(settings.service_log_file)
    checks.append({"key": "log", "ok": log.exists(), "detail": f"فایل گزارش: {log.resolve()}"})
    checks.append({"key": "ai", "ok": bool(_ai_token()), "detail": "کلید سرویس هوش مصنوعی تنظیم شده" if _ai_token() else "کلید سرویس هوش مصنوعی تنظیم نشده"})
    return {"version": settings.app_version, "environment": settings.environment,
            "python": sys.version.split()[0], "os": platform.platform(), "pid": os.getpid(), "checks": checks}


@router.get("/service-log")
def service_log(lines: int = 200, user: User = Depends(admin_only)):
    lines = max(10, min(lines, 2000))
    log = Path(settings.service_log_file)
    if not log.exists():
        return {"exists": False, "text": ""}
    content = log.read_text("utf-8", errors="replace").splitlines()[-lines:]
    return {"exists": True, "text": "\n".join(content)}


class AiSettingsIn(BaseModel):
    token: str = Field(min_length=8, max_length=500)


@router.post("/ai-settings")
def save_ai_settings(data: AiSettingsIn, user: User = Depends(admin_only)):
    path = Path(settings.ai_settings_file)
    path.write_text(json.dumps({"token": data.token.strip()}), "utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return {"ok": True}


class DiagnoseIn(BaseModel):
    log: str = Field(min_length=1, max_length=20000)
    context: str = Field(default="", max_length=2000)


def _call_ai(log: str, context: str, token: str) -> dict:
    body = json.dumps({"log": log, "context": context}).encode("utf-8")
    req = urllib.request.Request(settings.ai_diagnose_url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=90) as resp:  # noqa: S310 - fixed https URL from settings
        return json.loads(resp.read().decode("utf-8"))


@router.post("/ai-diagnose")
def ai_diagnose(data: DiagnoseIn, user: User = Depends(admin_only)):
    token = _ai_token()
    if not token:
        raise HTTPException(400, "ابتدا کلید سرویس هوش مصنوعی را در بخش عیب‌یابی وارد کنید")
    try:
        result = _call_ai(data.log, data.context, token)
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise HTTPException(400, "کلید سرویس هوش مصنوعی نادرست است")
        try:
            message = json.loads(exc.read().decode("utf-8")).get("error")
        except Exception:  # noqa: BLE001
            message = None
        raise HTTPException(502, message or "سرویس هوش مصنوعی پاسخ نداد")
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(502, "اتصال به اینترنت یا سرویس هوش مصنوعی برقرار نشد")
    if not isinstance(result, dict) or "cause" not in result:
        raise HTTPException(502, "پاسخ سرویس هوش مصنوعی نامعتبر بود")
    return {"cause": str(result["cause"]), "severity": str(result.get("severity", "medium")),
            "steps": [str(s) for s in result.get("steps", [])][:20]}
