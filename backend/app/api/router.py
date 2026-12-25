from __future__ import annotations
import csv
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import secrets
from app.services.jalali import app_tz
import zipfile
from datetime import datetime, timezone, timedelta
import jwt
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, Request, Header
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse, FileResponse, JSONResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from sqlalchemy import select, or_, func, and_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.client_ip import client_ip as resolve_client_ip
from app.core.config import settings
from app.core.security import (get_current_user, require_roles, hash_password, verify_password,
                               create_access_token, require_case_access, new_refresh_token, refresh_token_hash)
from app.db.session import get_db
from app.models import (User, UserSession, Driver, CargoOwner, TruckCase, ExpenseCategory, Expense, Receipt,
                        BankAccount, BankLine, Attachment, ExportBatch, ExportBatchItem, CaseDeletionRequest, AuditLog,
                        LoginThrottle, AppSetting, utcnow)
from app.schemas import (ExportIn, DeletionRequestIn, DeletionDecisionIn, BackupSettingsIn, AuditRetentionIn, ClientErrorIn, LoginIn, UserCreate, UserUpdate, DriverIn, OwnerIn, CaseIn, CaseUpdate,
                         CategoryIn, ExpenseIn, ExpenseUpdate, ReceiptIn, ReceiptUpdate, BankIn, BankUpdate, BankLineIn, BankLineUpdate,
                         StatusIn, AckIn, RefreshIn, DriverUpdate, OwnerUpdate,
                         PasswordChangeIn, ModulesIn, SingleUserLockIn)
from app.services.jalali import jalali_date, local_time, file_stamp
from app.services.audit import log_action
from app.services.backup import (build_backup, get_backup_settings, save_backup_settings, list_backups,
                                 backup_folder, mirror_folder, save_backup_to_folder, last_auto_mirror_saved)
from app.services.errors import record_error, recent_errors
from app.services.audit_retention import get_retention, retention_status, save_retention
from app.services.serials import next_case_number
from app.services.reports_pdf import build_bank_report_pdf, build_cases_report_pdf
from app.services import single_user

router = APIRouter()
log = logging.getLogger("gomrok")
ADMIN_ROLES = ("ADMIN",)
MANAGER_ROLES = ("ADMIN", "OPERATIONS_MANAGER")
ACCOUNTING_SEND_ROLES = (*MANAGER_ROLES, "RECORDER")
ACCOUNTING_INBOX_ROLES = (*ACCOUNTING_SEND_ROLES, "ACCOUNTING")
BANK_ROLES = (*MANAGER_ROLES, "ACCOUNTING")
ENTRY_ROLES = (*BANK_ROLES, "RECORDER")
CASE_READ_ROLES = ("ADMIN", "OPERATIONS_MANAGER", "ACCOUNTING", "RECORDER")


def as_float(value):
    """Numeric columns come back as Decimal; JSON and Excel need a plain float."""
    return float(value) if value is not None else None


def request_payload_hash(data) -> str:
    payload = json.dumps(data.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def usd_amount(amount_rial: int, amount_usd: float | None, exchange_rate: float | None):
    """Fill the dollar amount from the rate when the caller did not send one."""
    if amount_usd is None and exchange_rate:
        return round(amount_rial / float(exchange_rate), 2)
    return amount_usd


def require_receipt_amount(amount_rial: int, amount_usd: float | None) -> None:
    if amount_rial <= 0 and not amount_usd:
        raise HTTPException(422, "مبلغ واریزی را وارد کنید")


def require_bank_account(db: Session, account_title: str) -> None:
    if not db.scalar(select(BankAccount.id).where(BankAccount.account_title == account_title)):
        raise HTTPException(422, "حساب بانکی در فهرست حساب‌ها تعریف نشده است")


def replay_existing_expense(existing: Expense, data: ExpenseIn, request_hash: str,
                            db: Session, user: User) -> JSONResponse:
    # A retry is still an authenticated read. Do not let a caller probe another
    # recorder's expense by guessing/reusing its client UUID.
    existing_case = get_case(db, existing.truck_case_id)
    require_case_access(user, existing_case)
    same_payload = (existing.truck_case_id == data.truck_case_id and
                    existing.category_id == data.category_id and
                    same_instant(existing.occurred_at, data.occurred_at) and
                    existing.description == data.description)
    if existing.client_payload_hash:
        same_payload = existing.client_payload_hash == request_hash
    if not same_payload:
        raise HTTPException(409, detail={"message": "شناسه یکتای هزینه قبلاً با اطلاعات متفاوت ثبت شده است",
                                         "server_record": jsonable_encoder(expense_dict(existing))})
    return JSONResponse(status_code=200, content=jsonable_encoder(expense_dict(existing)))


def same_instant(left: datetime | None, right: datetime | None) -> bool:
    if left is None or right is None:
        return left is right
    if left.tzinfo is None and right.tzinfo is not None:
        left = left.replace(tzinfo=right.tzinfo)
    elif right.tzinfo is None and left.tzinfo is not None:
        right = right.replace(tzinfo=left.tzinfo)
    return left == right


MODULE_KEYS = ("dashboard", "cases", "new-case", "expense", "receipt", "banks", "accounting", "transfer",
               "imports", "sync", "reports", "settings", "users", "diagnostics")


def parse_modules(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
        return [x for x in value if x in MODULE_KEYS] if isinstance(value, list) else None
    except ValueError:
        return None


def encode_modules(values: list[str] | None) -> str | None:
    if values is None:
        return None
    bad = [x for x in values if x not in MODULE_KEYS]
    if bad:
        raise HTTPException(422, f"بخش نامعتبر: {', '.join(bad)}")
    return json.dumps(sorted(set(values)))


def next_user_code(db: Session) -> str:
    codes = db.scalars(select(User.user_code).where(User.user_code.is_not(None))).all()
    numbers = [int(c[2:]) for c in codes if c and c.startswith("U-") and c[2:].isdigit()]
    return f"U-{(max(numbers) + 1 if numbers else 1):04d}"


def user_dict(u: User):
    return {"id": u.id, "user_code": u.user_code, "username": u.username, "full_name": u.full_name, "mobile": u.mobile,
            "role": u.role, "is_active": u.is_active, "last_login": u.last_login, "created_at": u.created_at,
            "allowed_modules": parse_modules(u.allowed_modules)}


def driver_dict(d: Driver):
    return {"id": d.id, "full_name": d.full_name, "mobile": d.mobile, "national_code": d.national_code, "notes": d.notes}


def owner_dict(o: CargoOwner):
    return {"id": o.id, "name": o.name, "mobile": o.mobile, "economic_code": o.economic_code, "national_id": o.national_id, "notes": o.notes}


def category_dict(c: ExpenseCategory):
    return {"id": c.id, "name": c.name, "expense_type": c.expense_type,
            "default_amount_rial": c.default_amount_rial, "amount_editable": c.amount_editable,
            "requires_attachment": c.requires_attachment, "is_active": c.is_active,
            "sort_order": c.sort_order, "description": c.description, "effective_from": c.effective_from}


def expense_dict(e: Expense):
    return {"id": e.id, "client_uuid": e.client_uuid, "truck_case_id": e.truck_case_id,
            "category_id": e.category_id, "category_name": e.category_name_snapshot,
            "expense_type": e.expense_type_snapshot, "amount_rial": e.amount_rial,
            "amount_usd": as_float(e.amount_usd), "exchange_rate": as_float(e.exchange_rate),
            "bank_account": e.bank_account,
            "occurred_at": e.occurred_at, "description": e.description, "created_by": e.created_by,
            "created_at": e.created_at, "version": e.version}


def receipt_dict(r: Receipt):
    return {"id": r.id, "client_uuid": r.client_uuid, "truck_case_id": r.truck_case_id,
            "amount_rial": r.amount_rial, "amount_usd": as_float(r.amount_usd), "exchange_rate": as_float(r.exchange_rate),
            "receipt_type": r.receipt_type, "bank_account": r.bank_account,
            "occurred_at": r.occurred_at, "description": r.description, "created_by": r.created_by,
            "created_at": r.created_at, "version": r.version}


def bank_dict(b: BankAccount):
    return {"id": b.id, "bank_name": b.bank_name, "account_title": b.account_title,
            "account_number": b.account_number, "sheba": b.sheba, "card_number": b.card_number,
            "account_type": b.account_type, "holder_name": b.holder_name, "branch": b.branch,
            "opened_date_jalali": b.opened_date_jalali, "opening_balance_rial": b.opening_balance_rial,
            "opening_balance_usd": as_float(b.opening_balance_usd),
            "is_active": b.is_active, "note": b.note, "version": b.version}


def bank_line_dict(line: BankLine):
    return {"id": line.id, "bank_account": line.bank_account, "occurred_at": line.occurred_at,
            "description": line.description, "reference": line.reference,
            "debit_rial": line.debit_rial, "credit_rial": line.credit_rial,
            "title": line.title, "reason": line.reason, "created_by": line.created_by, "version": line.version}


def replay_existing_receipt(existing: Receipt, data: ReceiptIn, request_hash: str,
                            db: Session, user: User) -> JSONResponse:
    require_case_access(user, get_case(db, existing.truck_case_id))
    if existing.client_payload_hash:
        same_payload = existing.client_payload_hash == request_hash
    else:
        # Rows written before the payload hash was stored fall back to field comparison.
        same_payload = (existing.truck_case_id == data.truck_case_id and
                        existing.amount_rial == data.amount_rial and
                        existing.receipt_type == data.receipt_type.strip().upper() and
                        same_instant(existing.occurred_at, data.occurred_at))
    if not same_payload:
        raise HTTPException(409, detail={"message": "شناسه یکتای واریزی قبلاً با اطلاعات متفاوت ثبت شده است",
                                         "server_record": jsonable_encoder(receipt_dict(existing))})
    return JSONResponse(status_code=200, content=jsonable_encoder(receipt_dict(existing)))


def case_dict(c: TruckCase, include_totals=True):
    result = {"id": c.id, "case_number": c.case_number, "tractor_plate": c.tractor_plate,
              "driver_id": c.driver_id, "driver": driver_dict(c.driver) if c.driver else None,
              "cargo_owner_id": c.cargo_owner_id, "cargo_owner": owner_dict(c.cargo_owner) if c.cargo_owner else None,
              "entry_at": c.entry_at, "declaration_number": c.declaration_number,
              "cargo_type": c.cargo_type, "cargo_description": c.cargo_description, "notes": c.notes, "status": c.status,
              "created_by": c.created_by, "created_at": c.created_at, "updated_at": c.updated_at, "version": c.version}
    if include_totals:
        expenses = [e for e in (c.expenses or []) if not e.is_deleted]
        result.update({"expense_count": len(expenses),
                       "fixed_total_rial": sum(e.amount_rial for e in expenses if e.expense_type_snapshot == "FIXED"),
                       "variable_total_rial": sum(e.amount_rial for e in expenses if e.expense_type_snapshot == "VARIABLE"),
                       "total_expenses_rial": sum(e.amount_rial for e in expenses),
                       "attachment_count": len(c.attachments or [])})
    return result


def get_case(db: Session, case_id: str) -> TruckCase:
    case = db.scalar(select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner),
                                                joinedload(TruckCase.expenses), joinedload(TruckCase.attachments)).where(TruckCase.id == case_id))
    if not case:
        raise HTTPException(404, "پرونده یافت نشد")
    return case


def can_edit_case(user: User, case: TruckCase):
    require_case_access(user, case)
    if case.status in {"READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"} and user.role not in MANAGER_ROLES and not (user.role == "ACCOUNTING" and case.status == "READY_FOR_ACCOUNTING"):
        raise HTTPException(409, "پرونده تأیید یا ارسال شده است؛ اصلاح فقط با مجوز مدیر عملیات مجاز است")


@router.get("/health")
def health():
    """Liveness: the process answers HTTP. It does not touch the database."""
    return {"status": "ok", "service": "gomrok-backend", "version": settings.app_version, "time": utcnow()}


def start_session(db: Session, user: User, request: Request, client_ip: str, auto: bool = False) -> dict:
    """Create a refresh-token session and return the token bundle (shared by password and local sign-in)."""
    refresh = new_refresh_token()
    now = utcnow()
    session = UserSession(
        id=str(uuid4()), user_id=user.id, refresh_token_hash=refresh_token_hash(refresh),
        device_id=request.headers.get("X-Device-ID"), user_agent=request.headers.get("user-agent", "")[:300],
        ip_address=client_ip or None, created_at=now, last_used_at=now,
        expires_at=now + timedelta(days=settings.refresh_token_days),
    )
    user.last_login = now
    db.add(session)
    new_value = {"username": user.username, "ip": client_ip, "session_id": session.id}
    if auto:
        new_value["auto"] = True
    log_action(db, user.id, "LOGIN", "User", user.id, new_value=new_value)
    db.commit()
    return {"access_token": create_access_token(user, session.id), "refresh_token": refresh,
            "token_type": "bearer", "expires_in": settings.access_token_minutes * 60,
            "refresh_expires_in": settings.refresh_token_days * 86400, "session_id": session.id,
            "user": user_dict(user)}


@router.get("/mode")
def app_mode(db: Session = Depends(get_db)):
    """Which edition is running (public): the page decides between auto sign-in and the login form."""
    return single_user.mode_summary(db)


@router.post("/auth/local-session")
def local_session(request: Request, db: Session = Depends(get_db),
                  x_local_token: str | None = Header(default=None, alias="X-Local-Token")):
    """Single-user edition: sign the owner in without a password.

    Only answers on this computer (loopback) and, when the desktop shell supplied one, only with its
    per-launch secret, so a web page or another local program cannot open a session by guessing.
    """
    if not settings.single_user_mode or single_user.lock_enabled(db):
        raise HTTPException(404, "ورود خودکار فعال نیست")
    client_ip = resolve_client_ip(request)
    if not single_user.is_loopback(client_ip):
        raise HTTPException(403, "ورود خودکار فقط روی همین رایانه مجاز است")
    expected = settings.local_session_token
    if expected and not secrets.compare_digest((x_local_token or "").encode(), expected.encode()):
        raise HTTPException(403, "کلید ورود خودکار معتبر نیست")
    owner = single_user.get_owner(db)
    if not owner:
        raise HTTPException(503, "حساب مالک پیدا نشد")
    # One person, one open session: older sessions of the owner are closed.
    for old in db.scalars(select(UserSession).where(UserSession.user_id == owner.id, UserSession.revoked_at.is_(None))).all():
        old.revoked_at = utcnow()
    return start_session(db, owner, request, client_ip, auto=True)


@router.put("/single-user/lock")
def single_user_lock(data: SingleUserLockIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Optional app lock: with it on, the app asks for the owner's password every time it opens."""
    single_user.require_single_user()
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(400, "رمز عبور فعلی صحیح نیست")
    single_user.set_lock(db, data.enabled)
    log_action(db, user.id, "SINGLE_USER_LOCK", "AppSetting", "single_user", new_value={"enabled": data.enabled})
    db.commit()
    return single_user.mode_summary(db)


@router.post("/auth/login")
def login(data: LoginIn, request: Request, db: Session = Depends(get_db)):
    client_ip = resolve_client_ip(request)
    if settings.single_user_mode:
        owner = single_user.get_owner(db)
        if not owner or data.username != owner.username:
            raise HTTPException(401, "نام کاربری یا رمز عبور صحیح نیست")
    throttle_key = hashlib.sha256(f"{data.username}|{client_ip}".encode("utf-8")).hexdigest()
    throttle = db.get(LoginThrottle, throttle_key)
    now = utcnow()
    if throttle and throttle.locked_until:
        locked_until = throttle.locked_until if throttle.locked_until.tzinfo else throttle.locked_until.replace(tzinfo=timezone.utc)
        if locked_until > now:
            retry = max(1, int((locked_until - now).total_seconds()))
            raise HTTPException(429, "به علت تلاش ناموفق مکرر، ورود موقتاً محدود شده است", headers={"Retry-After": str(retry)})
    user = db.scalar(select(User).where(User.username == data.username))
    if not user or not user.is_active or not verify_password(data.password, user.password_hash):
        if not throttle:
            throttle = LoginThrottle(key_hash=throttle_key, failures=0, window_started_at=now, updated_at=now)
            db.add(throttle)
        window_start = throttle.window_started_at if throttle.window_started_at.tzinfo else throttle.window_started_at.replace(tzinfo=timezone.utc)
        if (now - window_start).total_seconds() > 900:
            throttle.failures = 0
            throttle.window_started_at = now
        throttle.failures += 1
        throttle.updated_at = now
        if throttle.failures >= 8:
            throttle.locked_until = now + timedelta(minutes=15)
        log_action(db, user.id if user else None, "LOGIN_FAILED", "User", user.id if user else throttle_key[:36],
                   new_value={"username": data.username, "ip": client_ip})
        db.commit()
        if throttle.locked_until:
            raise HTTPException(429, "به علت تلاش ناموفق مکرر، ورود به مدت ۱۵ دقیقه محدود شد", headers={"Retry-After": "900"})
        raise HTTPException(401, "نام کاربری یا رمز عبور صحیح نیست")
    if throttle:
        throttle.failures = 0
        throttle.locked_until = None
        throttle.window_started_at = now
        throttle.updated_at = now
    return start_session(db, user, request, client_ip)


@router.post("/auth/refresh")
def refresh_auth(data: RefreshIn, db: Session = Depends(get_db)):
    session = db.scalar(select(UserSession).where(UserSession.refresh_token_hash == refresh_token_hash(data.refresh_token)))
    if not session or session.revoked_at is not None:
        raise HTTPException(401, "نشست قابل تمدید نیست؛ دوباره وارد شوید")
    expiry = session.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= datetime.now(timezone.utc):
        session.revoked_at = utcnow(); db.commit()
        raise HTTPException(401, "نشست منقضی شده است؛ دوباره وارد شوید")
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        session.revoked_at = utcnow(); db.commit()
        raise HTTPException(401, "کاربر غیرفعال است")
    rotated = new_refresh_token()
    session.refresh_token_hash = refresh_token_hash(rotated)
    session.last_used_at = utcnow()
    db.commit()
    return {"access_token": create_access_token(user, session.id), "refresh_token": rotated,
            "token_type": "bearer", "expires_in": settings.access_token_minutes * 60,
            "refresh_expires_in": settings.refresh_token_days * 86400, "session_id": session.id,
            "user": user_dict(user)}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user)):
    return user_dict(user)


@router.get("/auth/sessions")
def list_sessions(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(UserSession).order_by(UserSession.last_used_at.desc())
    if user.role != "ADMIN":
        stmt = stmt.where(UserSession.user_id == user.id)
    now = utcnow()
    current_id = None
    try:
        auth = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        current_id = jwt.decode(auth, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]).get("sid") if auth else None
    except Exception:
        current_id = None
    sessions = db.scalars(stmt.limit(200)).all()
    result = []
    for s in sessions:
        owner = db.get(User, s.user_id)
        expires = s.expires_at if s.expires_at.tzinfo else s.expires_at.replace(tzinfo=timezone.utc)
        result.append({"id": s.id, "user_id": s.user_id, "username": owner.username if owner else "—",
                       "full_name": owner.full_name if owner else "—", "device_id": s.device_id,
                       "user_agent": s.user_agent, "ip_address": s.ip_address,
                       "created_at": s.created_at, "last_used_at": s.last_used_at,
                       "expires_at": s.expires_at, "is_active": s.revoked_at is None and expires > now,
                       "is_current": s.id == current_id})
    return result


@router.delete("/auth/sessions/{session_id}")
def revoke_session(session_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    session = db.get(UserSession, session_id)
    if not session:
        raise HTTPException(404, "نشست یافت نشد")
    if session.user_id != user.id and user.role != "ADMIN":
        raise HTTPException(404, "نشست یافت نشد")
    if session.revoked_at is None:
        session.revoked_at = utcnow()
        db.commit()
    return {"id": session.id, "revoked": True}


@router.post("/auth/logout")
def logout(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    authorization = request.headers.get("authorization", "")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        session = db.get(UserSession, payload.get("sid"))
    except Exception:
        session = None
    if session and session.user_id == user.id and session.revoked_at is None:
        session.revoked_at = utcnow()
    log_action(db, user.id, "LOGOUT", "User", user.id, new_value={"username": user.username})
    db.commit()
    return {"logged_out": True}


@router.post("/auth/change-password")
def change_own_password(data: PasswordChangeIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(400, "رمز عبور فعلی صحیح نیست")
    user.password_hash = hash_password(data.new_password)
    log_action(db, user.id, "PASSWORD_CHANGE", "User", user.id, new_value={"self_service": True})
    db.commit()
    return {"changed": True}


@router.get("/settings/modules")
def get_modules(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(AppSetting, "modules")
    rules = json.loads(row.value) if row else {}
    return {"modules": {k: rules.get(k, {"enabled": True, "users": None}) for k in MODULE_KEYS}}


@router.put("/settings/modules")
def put_modules(data: ModulesIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    bad = [k for k in data.modules if k not in MODULE_KEYS]
    if bad:
        raise HTTPException(422, f"بخش نامعتبر: {', '.join(bad)}")
    rules = {k: v.model_dump() for k, v in data.modules.items()}
    # The admin must never lock themselves out of the screens that manage access.
    for key in ("users", "settings"):
        if key in rules:
            rules[key]["enabled"] = True
            rules[key]["users"] = None
    row = db.get(AppSetting, "modules")
    old = row.value if row else None
    if row:
        row.value = json.dumps(rules, ensure_ascii=False); row.updated_at = utcnow()
    else:
        db.add(AppSetting(key="modules", value=json.dumps(rules, ensure_ascii=False), updated_at=utcnow()))
    log_action(db, user.id, "UPDATE_MODULES", "AppSetting", "modules", old, rules)
    db.commit()
    return {"modules": rules}


@router.get("/admin/backup")
def admin_backup(password: str | None = Query(default=None, max_length=200),
                db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Full backup ZIP: every table as JSON plus the stored documents, named with a Jalali date-time.
    When 'password' is given the ZIP is encrypted with AES-256 (WinZip-compatible)."""
    name, data = build_backup(db, password=password)
    log_action(db, user.id, "BACKUP", "System", "backup", new_value={"file": name, "encrypted": bool(password)})
    db.commit()
    return StreamingResponse(io.BytesIO(data), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/settings/backup")
def read_backup_settings(db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    cfg = get_backup_settings(db)
    return {"settings": {**cfg, "last_auto_mirror_saved": last_auto_mirror_saved(cfg)}, "backups": list_backups(cfg)}


@router.put("/settings/backup")
def update_backup_settings(data: BackupSettingsIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    old = get_backup_settings(db)
    values = data.model_dump()
    values["mirror_folder"] = values["mirror_folder"].strip()
    try:
        primary = backup_folder(values)
        mirror = mirror_folder(values)
    except OSError:
        raise HTTPException(422, "پوشه پشتیبان قابل ساخت یا نوشتن نیست؛ مسیر دیگری انتخاب کنید")
    if mirror and mirror.resolve() == primary.resolve():
        raise HTTPException(422, "پوشه دوم نباید با پوشه اصلی یکی باشد؛ مسیر دیگری انتخاب کنید")
    cfg = save_backup_settings(db, values)
    log_action(db, user.id, "UPDATE_BACKUP_SETTINGS", "AppSetting", "backup", old, cfg)
    db.commit()
    return {"settings": {**cfg, "last_auto_mirror_saved": last_auto_mirror_saved(cfg)}, "backups": list_backups(cfg)}


@router.post("/admin/backups/run")
def run_backup_to_folder(password: str | None = Query(default=None, max_length=200),
                        db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    try:
        result = save_backup_to_folder(db, password=password)
    except OSError:
        raise HTTPException(500, "ذخیره نسخه پشتیبان در پوشه انجام نشد؛ مسیر پوشه را در تنظیمات بررسی کنید")
    log_action(db, user.id, "BACKUP", "System", "backup", new_value={"file": result["name"], "folder": result["folder"], "encrypted": bool(password)})
    db.commit()
    return {**result, "backups": list_backups(get_backup_settings(db))}


@router.get("/admin/errors")
def admin_errors(limit: int = Query(200, ge=1, le=500), user: User = Depends(require_roles(*ADMIN_ROLES))):
    return recent_errors(limit)


@router.post("/errors/client")
def report_client_error(data: ClientErrorIn, user: User = Depends(get_current_user)):
    ref = record_error("app", data.message, data.detail, data.path, user.username)
    return {"ref": ref}


@router.get("/users")
def list_users(db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    single_user.forbid_in_single_user()
    return [user_dict(u) for u in db.scalars(select(User).order_by(User.created_at.desc())).all()]


@router.post("/users", status_code=201)
def create_user(data: UserCreate, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    single_user.forbid_in_single_user()
    if data.role not in {"ADMIN", "OPERATIONS_MANAGER", "RECORDER", "ACCOUNTING"}:
        raise HTTPException(422, "نقش کاربر نامعتبر است")
    if db.scalar(select(User).where(User.username == data.username)):
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است")
    obj = User(id=str(uuid4()), username=data.username, password_hash=hash_password(data.password),
               full_name=data.full_name, mobile=data.mobile, role=data.role, is_active=True,
               user_code=next_user_code(db), allowed_modules=encode_modules(data.allowed_modules))
    db.add(obj); db.flush()
    log_action(db, user.id, "CREATE", "User", obj.id, new_value=user_dict(obj))
    db.commit(); db.refresh(obj)
    return user_dict(obj)


@router.patch("/users/{user_id}")
def update_user(user_id: str, data: UserUpdate, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    single_user.forbid_in_single_user()
    obj = db.get(User, user_id)
    if not obj: raise HTTPException(404, "کاربر یافت نشد")
    old = user_dict(obj)
    values = data.model_dump(exclude_unset=True)
    password = values.pop("password", None)
    if "allowed_modules" in values:
        values["allowed_modules"] = encode_modules(values["allowed_modules"])
    if "role" in values and values["role"] not in {"ADMIN", "OPERATIONS_MANAGER", "RECORDER", "ACCOUNTING"}:
        raise HTTPException(422, "نقش نامعتبر است")
    if obj.id == user.id and (values.get("is_active") is False or values.get("role", obj.role) != "ADMIN"):
        raise HTTPException(409, "مدیر واردشده نمی‌تواند حساب یا نقش خودش را غیرفعال/تنزل دهد")
    would_remove_admin = obj.role == "ADMIN" and obj.is_active and (values.get("is_active") is False or values.get("role", obj.role) != "ADMIN")
    if would_remove_admin:
        active_admins = db.scalar(select(func.count()).select_from(User).where(User.role == "ADMIN", User.is_active.is_(True))) or 0
        if active_admins <= 1:
            raise HTTPException(409, "حداقل یک مدیر فعال باید در سامانه باقی بماند")
    for k, v in values.items(): setattr(obj, k, v)
    if password: obj.password_hash = hash_password(password)
    if password or values.get("is_active") is False or "role" in values:
        for session in db.scalars(select(UserSession).where(UserSession.user_id == obj.id, UserSession.revoked_at.is_(None))).all():
            session.revoked_at = utcnow()
    log_action(db, user.id, "UPDATE", "User", obj.id, old, {**values, "password_changed": bool(password)})
    db.commit(); db.refresh(obj)
    return user_dict(obj)


@router.get("/drivers")
def list_drivers(q: str = Query(default="", max_length=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(Driver)
    if q: stmt = stmt.where(or_(Driver.full_name.ilike(f"%{q}%"), Driver.mobile.ilike(f"%{q}%"), Driver.national_code.ilike(f"%{q}%")))
    return [driver_dict(x) for x in db.scalars(stmt.order_by(Driver.full_name).limit(100)).all()]


@router.post("/drivers", status_code=201)
def create_driver(data: DriverIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    payload = data.model_dump(); obj_id = payload.pop("id", None)
    obj = db.get(Driver, obj_id) if obj_id else None
    if obj:
        if any(getattr(obj, key) != value for key, value in payload.items()):
            raise HTTPException(409, "شناسه راننده قبلاً با اطلاعات متفاوت ثبت شده است")
        return JSONResponse(status_code=200, content=jsonable_encoder(driver_dict(obj)))
    obj = Driver(id=obj_id or str(uuid4()), **payload)
    db.add(obj); db.flush(); log_action(db, user.id, "CREATE", "Driver", obj.id, new_value=data.model_dump())
    db.commit(); db.refresh(obj); return driver_dict(obj)


@router.patch("/drivers/{driver_id}")
def update_driver(driver_id: str, data: DriverUpdate, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    obj = db.get(Driver, driver_id)
    if not obj: raise HTTPException(404, "راننده یافت نشد")
    old = driver_dict(obj)
    for key, value in data.model_dump().items(): setattr(obj, key, value)
    log_action(db, user.id, "UPDATE", "Driver", obj.id, old, driver_dict(obj))
    db.commit(); db.refresh(obj); return driver_dict(obj)


@router.get("/owners")
def list_owners(q: str = Query(default="", max_length=100), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(CargoOwner)
    if q: stmt = stmt.where(or_(CargoOwner.name.ilike(f"%{q}%"), CargoOwner.mobile.ilike(f"%{q}%"), CargoOwner.national_id.ilike(f"%{q}%"), CargoOwner.economic_code.ilike(f"%{q}%")))
    return [owner_dict(x) for x in db.scalars(stmt.order_by(CargoOwner.name).limit(100)).all()]


@router.post("/owners", status_code=201)
def create_owner(data: OwnerIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    payload = data.model_dump(); obj_id = payload.pop("id", None)
    obj = db.get(CargoOwner, obj_id) if obj_id else None
    if obj:
        if any(getattr(obj, key) != value for key, value in payload.items()):
            raise HTTPException(409, "شناسه صاحب بار قبلاً با اطلاعات متفاوت ثبت شده است")
        return JSONResponse(status_code=200, content=jsonable_encoder(owner_dict(obj)))
    obj = CargoOwner(id=obj_id or str(uuid4()), **payload)
    db.add(obj); db.flush(); log_action(db, user.id, "CREATE", "CargoOwner", obj.id, new_value=data.model_dump())
    db.commit(); db.refresh(obj); return owner_dict(obj)


@router.patch("/owners/{owner_id}")
def update_owner(owner_id: str, data: OwnerUpdate, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    obj = db.get(CargoOwner, owner_id)
    if not obj: raise HTTPException(404, "صاحب بار یافت نشد")
    old = owner_dict(obj)
    for key, value in data.model_dump().items(): setattr(obj, key, value)
    log_action(db, user.id, "UPDATE", "CargoOwner", obj.id, old, owner_dict(obj))
    db.commit(); db.refresh(obj); return owner_dict(obj)


@router.get("/categories")
def list_categories(active_only: bool = True, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(ExpenseCategory)
    if active_only: stmt = stmt.where(ExpenseCategory.is_active.is_(True))
    return [category_dict(c) for c in db.scalars(stmt.order_by(ExpenseCategory.sort_order, ExpenseCategory.name)).all()]


@router.post("/categories", status_code=201)
def create_category(data: CategoryIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    if data.expense_type == "FIXED" and data.default_amount_rial is None:
        raise HTTPException(422, "برای هزینه ثابت مبلغ پیش‌فرض لازم است")
    if db.scalar(select(ExpenseCategory).where(ExpenseCategory.name == data.name)):
        raise HTTPException(409, "عنوان دسته هزینه تکراری است")
    obj = ExpenseCategory(id=str(uuid4()), **data.model_dump())
    db.add(obj); db.flush(); log_action(db, user.id, "CREATE", "ExpenseCategory", obj.id, new_value=data.model_dump())
    db.commit(); db.refresh(obj); return category_dict(obj)


@router.patch("/categories/{category_id}")
def update_category(category_id: str, data: CategoryIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    obj = db.get(ExpenseCategory, category_id)
    if not obj: raise HTTPException(404, "دسته هزینه یافت نشد")
    if data.expense_type == "FIXED" and data.default_amount_rial is None:
        raise HTTPException(422, "برای هزینه ثابت مبلغ پیش‌فرض لازم است")
    duplicate = db.scalar(select(ExpenseCategory).where(ExpenseCategory.name == data.name, ExpenseCategory.id != obj.id))
    if duplicate:
        raise HTTPException(409, "عنوان دسته هزینه تکراری است")
    old = category_dict(obj)
    for k, v in data.model_dump().items(): setattr(obj, k, v)
    log_action(db, user.id, "UPDATE_TARIFF", "ExpenseCategory", obj.id, old, data.model_dump())
    db.commit(); db.refresh(obj); return category_dict(obj)


@router.post("/cases", status_code=201)
def create_case(data: CaseIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    if data.driver_id and not db.get(Driver, data.driver_id): raise HTTPException(422, "راننده انتخاب‌شده وجود ندارد")
    if data.cargo_owner_id and not db.get(CargoOwner, data.cargo_owner_id): raise HTTPException(422, "صاحب بار انتخاب‌شده وجود ندارد")
    # Case number collision is guarded by its unique DB index; retry a few times under concurrent requests.
    if data.id and db.get(TruckCase, data.id):
        existing_case = get_case(db, data.id)
        require_case_access(user, existing_case)
        same_payload = (existing_case.tractor_plate == data.tractor_plate.strip() and
                        existing_case.driver_id == data.driver_id and existing_case.cargo_owner_id == data.cargo_owner_id and
                        same_instant(existing_case.entry_at, data.entry_at) and existing_case.declaration_number == data.declaration_number and
                        existing_case.cargo_type == data.cargo_type and
                        existing_case.cargo_description == data.cargo_description and existing_case.notes == data.notes)
        if not same_payload:
            raise HTTPException(409, detail={"message": "شناسه پرونده قبلاً با اطلاعات متفاوت ثبت شده است", "server_record": jsonable_encoder(case_dict(existing_case))})
        return JSONResponse(status_code=200, content=jsonable_encoder(case_dict(existing_case)))
    obj = None
    for attempt in range(4):
        obj = TruckCase(id=data.id or str(uuid4()), case_number=next_case_number(db), tractor_plate=data.tractor_plate.strip(),
                        driver_id=data.driver_id, cargo_owner_id=data.cargo_owner_id, entry_at=data.entry_at,
                        declaration_number=data.declaration_number, cargo_type=data.cargo_type,
                        cargo_description=data.cargo_description,
                        notes=data.notes, status="OPEN", created_by=user.id, version=1)
        try:
            with db.begin_nested():
                db.add(obj)
                db.flush()
            break
        except IntegrityError:
            # A client UUID collision is an idempotent replay only when both
            # ownership and the complete persisted business fields match.
            if data.id:
                concurrent = db.get(TruckCase, data.id)
                if concurrent:
                    concurrent = get_case(db, data.id)
                    require_case_access(user, concurrent)
                    same_payload = (concurrent.tractor_plate == data.tractor_plate.strip() and
                                    concurrent.driver_id == data.driver_id and concurrent.cargo_owner_id == data.cargo_owner_id and
                                    same_instant(concurrent.entry_at, data.entry_at) and concurrent.declaration_number == data.declaration_number and
                                    concurrent.cargo_type == data.cargo_type and
                                    concurrent.cargo_description == data.cargo_description and concurrent.notes == data.notes)
                    if same_payload:
                        return JSONResponse(status_code=200, content=jsonable_encoder(case_dict(concurrent)))
                    raise HTTPException(409, "شناسه پرونده هم‌زمان با اطلاعات متفاوت ثبت شده است")
            if attempt == 3:
                raise HTTPException(409, "شماره پرونده هم‌زمان ایجاد شد؛ دوباره تلاش کنید")
            # A concurrent unique case-number allocation won; generate a new serial.
    log_action(db, user.id, "CREATE", "TruckCase", obj.id, new_value={"case_number": obj.case_number, "tractor_plate": obj.tractor_plate})
    db.commit(); return case_dict(get_case(db, obj.id))


@router.get("/cases")
def list_cases(q: str = Query(default="", max_length=100), status_filter: str | None = None, from_date: datetime | None = None,
               to_date: datetime | None = None, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner),
                                     joinedload(TruckCase.expenses), joinedload(TruckCase.attachments))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(or_(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]), TruckCase.created_by == user.id))
    if q:
        stmt = stmt.outerjoin(Driver, TruckCase.driver_id == Driver.id).outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id).where(
            or_(TruckCase.case_number.ilike(f"%{q}%"), TruckCase.tractor_plate.ilike(f"%{q}%"),
                TruckCase.declaration_number.ilike(f"%{q}%"), Driver.full_name.ilike(f"%{q}%"), CargoOwner.name.ilike(f"%{q}%")))
    if status_filter: stmt = stmt.where(TruckCase.status == status_filter)
    if from_date: stmt = stmt.where(TruckCase.entry_at >= from_date)
    if to_date: stmt = stmt.where(TruckCase.entry_at <= to_date)
    stmt = stmt.order_by(TruckCase.entry_at.desc()).offset(offset).limit(limit)
    return [case_dict(c) for c in db.scalars(stmt).unique().all()]


@router.get("/cases/{case_id}")
def read_case(case_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = get_case(db, case_id); require_case_access(user, obj)
    result = case_dict(obj)
    result["expenses"] = [expense_dict(e) for e in sorted(obj.expenses, key=lambda x: x.occurred_at)]
    result["attachments"] = [{"id": a.id, "expense_id": a.expense_id, "original_name": a.original_name,
                               "content_type": a.content_type, "size_bytes": a.size_bytes, "checksum": a.checksum,
                               "uploaded_at": a.uploaded_at, "sync_status": a.sync_status} for a in obj.attachments]
    return result


@router.patch("/cases/{case_id}")
def update_case(case_id: str, data: CaseUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = get_case(db, case_id); can_edit_case(user, obj)
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه پرونده", "server_version": obj.version, "server_record": jsonable_encoder(case_dict(obj))})
    old = case_dict(obj)
    changes = data.model_dump(exclude_unset=True, exclude={"version"})
    if changes.get("driver_id") and not db.get(Driver, changes["driver_id"]): raise HTTPException(422, "راننده انتخاب‌شده وجود ندارد")
    if changes.get("cargo_owner_id") and not db.get(CargoOwner, changes["cargo_owner_id"]): raise HTTPException(422, "صاحب بار انتخاب‌شده وجود ندارد")
    for key, value in changes.items(): setattr(obj, key, value)
    obj.version += 1
    log_action(db, user.id, "UPDATE", "TruckCase", obj.id, old, changes)
    db.commit(); return case_dict(get_case(db, obj.id))


@router.post("/cases/{case_id}/status")
def change_case_status(case_id: str, data: StatusIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    obj = get_case(db, case_id)
    require_case_access(user, obj)
    if user.role == "RECORDER" and not ((obj.status == "OPEN" and data.target == "IN_PROGRESS") or
                                         (obj.status == "IN_PROGRESS" and data.target == "READY_FOR_ACCOUNTING")):
        raise HTTPException(403, "ثبت‌کننده فقط می‌تواند عملیات را شروع کند یا پرونده را آماده حسابداری کند")
    if user.role == "ACCOUNTING" and not (obj.status in {"READY_FOR_ACCOUNTING", "EXPORTED"} and data.target in {"IN_PROGRESS", "CLOSED"}):
        raise HTTPException(403, "نقش حسابداری فقط می‌تواند وضعیت پرونده‌های آماده و صادرشده را تغییر دهد")
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه پرونده", "server_version": obj.version})
    allowed = {"OPEN": {"IN_PROGRESS"}, "IN_PROGRESS": {"OPEN", "READY_FOR_ACCOUNTING"},
               "READY_FOR_ACCOUNTING": {"IN_PROGRESS"}, "EXPORTED": {"CLOSED"}, "CLOSED": set()}
    if data.target not in allowed.get(obj.status, set()): raise HTTPException(409, f"انتقال از {obj.status} به {data.target} مجاز نیست")
    if data.target == "READY_FOR_ACCOUNTING":
        if not obj.tractor_plate or not obj.entry_at: raise HTTPException(422, "اطلاعات اصلی پرونده ناقص است")
        if not data.no_pending_local_operations: raise HTTPException(409, "ابتدا همگام‌سازی دستگاه را کامل و وضعیت آن را تأیید کنید")
        expenses = db.scalars(select(Expense).where(Expense.truck_case_id == obj.id, Expense.is_deleted.is_(False))).all()
        for exp in expenses:
            if exp.requires_attachment_snapshot:
                attached = db.scalar(select(func.count()).select_from(Attachment).where(Attachment.expense_id == exp.id)) or 0
                if attached == 0: raise HTTPException(422, f"برای هزینه «{exp.category_name_snapshot}» سند اجباری ثبت نشده است")
    old_status = obj.status; obj.status = data.target; obj.version += 1
    log_action(db, user.id, "STATUS_CHANGE", "TruckCase", obj.id, {"status": old_status}, {"status": data.target, "note": data.note})
    db.commit(); return case_dict(get_case(db, obj.id))


@router.post("/expenses", status_code=201)
def create_expense(data: ExpenseIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    request_hash = request_payload_hash(data)
    existing = db.scalar(select(Expense).where(Expense.client_uuid == data.client_uuid))
    if existing:
        return replay_existing_expense(existing, data, request_hash, db, user)
    obj_case = get_case(db, data.truck_case_id); can_edit_case(user, obj_case)
    category = db.get(ExpenseCategory, data.category_id)
    if not category or not category.is_active: raise HTTPException(422, "دسته هزینه معتبر یا فعال نیست")
    amount = data.amount_rial
    if category.expense_type == "FIXED":
        if category.default_amount_rial is None: raise HTTPException(422, "مبلغ پیش‌فرض هزینه ثابت تعریف نشده است")
        if not category.amount_editable: amount = category.default_amount_rial
    if amount < 0: raise HTTPException(422, "مبلغ منفی مجاز نیست")
    amount_usd = data.amount_usd
    if amount_usd is None and data.exchange_rate:
        amount_usd = round(amount / float(data.exchange_rate), 2)
    obj = Expense(id=str(uuid4()), client_uuid=data.client_uuid, client_payload_hash=request_hash, truck_case_id=data.truck_case_id,
                  category_id=category.id, category_name_snapshot=category.name,
                  expense_type_snapshot=category.expense_type, requires_attachment_snapshot=category.requires_attachment, amount_rial=amount,
                  amount_usd=amount_usd, exchange_rate=data.exchange_rate, bank_account=data.bank_account,
                  occurred_at=data.occurred_at, description=data.description, created_by=user.id, version=1)
    try:
        with db.begin_nested():
            db.add(obj); db.flush()
    except IntegrityError:
        existing = db.scalar(select(Expense).where(Expense.client_uuid == data.client_uuid))
        if existing:
            return replay_existing_expense(existing, data, request_hash, db, user)
        raise HTTPException(409, "شناسه هزینه تکراری یا داده ناسازگار است")
    log_action(db, user.id, "CREATE", "Expense", obj.id, new_value=expense_dict(obj))
    db.commit(); db.refresh(obj); return expense_dict(obj)


@router.patch("/expenses/{expense_id}")
def update_expense(expense_id: str, data: ExpenseUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = db.get(Expense, expense_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "هزینه یافت نشد")
    case = get_case(db, obj.truck_case_id); can_edit_case(user, case)
    if user.role not in MANAGER_ROLES and obj.created_by != user.id: raise HTTPException(403, "اصلاح این هزینه مجاز نیست")
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه هزینه", "server_version": obj.version})
    if obj.expense_type_snapshot == "FIXED" and obj.category_id:
        category = db.get(ExpenseCategory, obj.category_id)
        if category and not category.amount_editable and data.amount_rial != obj.amount_rial:
            raise HTTPException(403, "تغییر مبلغ این هزینه ثابت طبق تنظیمات دسته مجاز نیست")
    old = expense_dict(obj); obj.amount_rial = data.amount_rial; obj.description = data.description
    for field in ("amount_usd", "exchange_rate", "bank_account"):
        if field in data.model_fields_set:
            setattr(obj, field, getattr(data, field))
    obj.version += 1
    log_action(db, user.id, "UPDATE_AMOUNT", "Expense", obj.id, old, expense_dict(obj))
    db.commit(); db.refresh(obj); return expense_dict(obj)


@router.delete("/expenses/{expense_id}")
def delete_expense(expense_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = db.get(Expense, expense_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "هزینه یافت نشد")
    case = get_case(db, obj.truck_case_id); can_edit_case(user, case)
    if user.role not in MANAGER_ROLES and obj.created_by != user.id: raise HTTPException(403, "حذف این هزینه مجاز نیست")
    old = expense_dict(obj)
    obj.is_deleted = True; obj.version += 1
    log_action(db, user.id, "DELETE", "Expense", obj.id, old, {"is_deleted": True})
    db.commit()
    return {"id": obj.id, "deleted": True, "audit_logged": True}


@router.post("/receipts", status_code=201)
def create_receipt(data: ReceiptIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    require_receipt_amount(data.amount_rial, data.amount_usd)
    request_hash = request_payload_hash(data)
    existing = db.scalar(select(Receipt).where(Receipt.client_uuid == data.client_uuid))
    if existing:
        return replay_existing_receipt(existing, data, request_hash, db, user)
    obj_case = get_case(db, data.truck_case_id); can_edit_case(user, obj_case)
    obj = Receipt(id=str(uuid4()), client_uuid=data.client_uuid, client_payload_hash=request_hash,
                  truck_case_id=data.truck_case_id, amount_rial=data.amount_rial,
                  amount_usd=usd_amount(data.amount_rial, data.amount_usd, data.exchange_rate),
                  exchange_rate=data.exchange_rate,
                  receipt_type=data.receipt_type.strip().upper(), bank_account=data.bank_account,
                  occurred_at=data.occurred_at, description=data.description, created_by=user.id, version=1)
    try:
        with db.begin_nested():
            db.add(obj); db.flush()
    except IntegrityError:
        existing = db.scalar(select(Receipt).where(Receipt.client_uuid == data.client_uuid))
        if existing:
            return replay_existing_receipt(existing, data, request_hash, db, user)
        raise HTTPException(409, "شناسه واریزی تکراری یا داده ناسازگار است")
    log_action(db, user.id, "CREATE", "Receipt", obj.id, new_value=receipt_dict(obj))
    db.commit(); db.refresh(obj); return receipt_dict(obj)


@router.patch("/receipts/{receipt_id}")
def update_receipt(receipt_id: str, data: ReceiptUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = db.get(Receipt, receipt_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "واریزی یافت نشد")
    case = get_case(db, obj.truck_case_id); can_edit_case(user, case)
    if user.role not in MANAGER_ROLES and obj.created_by != user.id: raise HTTPException(403, "اصلاح این واریزی مجاز نیست")
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه واریزی", "server_version": obj.version})
    require_receipt_amount(data.amount_rial, data.amount_usd)
    old = receipt_dict(obj)
    obj.amount_rial = data.amount_rial
    obj.amount_usd = usd_amount(data.amount_rial, data.amount_usd, data.exchange_rate)
    if "exchange_rate" in data.model_fields_set:
        obj.exchange_rate = data.exchange_rate
    obj.receipt_type = data.receipt_type.strip().upper(); obj.bank_account = data.bank_account
    if "occurred_at" in data.model_fields_set and data.occurred_at is not None:
        obj.occurred_at = data.occurred_at
    obj.description = data.description; obj.version += 1
    log_action(db, user.id, "UPDATE", "Receipt", obj.id, old, receipt_dict(obj))
    db.commit(); db.refresh(obj); return receipt_dict(obj)


@router.delete("/receipts/{receipt_id}")
def delete_receipt(receipt_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = db.get(Receipt, receipt_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "واریزی یافت نشد")
    case = get_case(db, obj.truck_case_id); can_edit_case(user, case)
    if user.role not in MANAGER_ROLES and obj.created_by != user.id: raise HTTPException(403, "حذف این واریزی مجاز نیست")
    old = receipt_dict(obj)
    obj.is_deleted = True; obj.version += 1
    log_action(db, user.id, "DELETE", "Receipt", obj.id, old, {"is_deleted": True})
    db.commit()
    return {"id": obj.id, "deleted": True, "audit_logged": True}


@router.get("/cases/{case_id}/receipts")
def list_receipts(case_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    case = get_case(db, case_id); require_case_access(user, case)
    return [receipt_dict(x) for x in db.scalars(select(Receipt).where(Receipt.truck_case_id == case_id, Receipt.is_deleted.is_(False)).order_by(Receipt.occurred_at)).all()]


def bank_balances(db: Session) -> dict[str, int]:
    """Real balance per account title: opening balance plus credits minus debits."""
    movements = dict(db.execute(
        select(BankLine.bank_account, func.coalesce(func.sum(BankLine.credit_rial - BankLine.debit_rial), 0))
        .where(BankLine.is_deleted.is_(False)).group_by(BankLine.bank_account)).all())
    return {b.account_title: (b.opening_balance_rial or 0) + int(movements.get(b.account_title, 0) or 0)
            for b in db.scalars(select(BankAccount)).all()}


@router.get("/banks")
def list_banks(active_only: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(BankAccount)
    if active_only:
        stmt = stmt.where(BankAccount.is_active.is_(True))
    balances = bank_balances(db)
    return [{**bank_dict(b), "balance_rial": balances.get(b.account_title, b.opening_balance_rial)}
            for b in db.scalars(stmt.order_by(BankAccount.bank_name, BankAccount.account_title)).all()]


@router.post("/banks", status_code=201)
def create_bank(data: BankIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    if db.scalar(select(BankAccount).where(BankAccount.account_title == data.account_title.strip())):
        raise HTTPException(409, "عنوان حساب تکراری است")
    fields = data.model_dump()
    fields["account_title"] = data.account_title.strip()
    obj = BankAccount(id=str(uuid4()), **fields, version=1)
    db.add(obj); db.flush()
    log_action(db, user.id, "CREATE", "BankAccount", obj.id, new_value=bank_dict(obj))
    db.commit(); db.refresh(obj); return bank_dict(obj)


@router.patch("/banks/{bank_id}")
def update_bank(bank_id: str, data: BankUpdate, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    obj = db.get(BankAccount, bank_id)
    if not obj: raise HTTPException(404, "حساب بانکی یافت نشد")
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه حساب", "server_version": obj.version})
    changes = data.model_dump(exclude_unset=True, exclude={"version"})
    if "account_title" in changes:
        title = (changes["account_title"] or "").strip()
        if not title: raise HTTPException(422, "عنوان حساب را بنویسید")
        duplicate = db.scalar(select(BankAccount).where(BankAccount.account_title == title, BankAccount.id != obj.id))
        if duplicate: raise HTTPException(409, "عنوان حساب تکراری است")
        changes["account_title"] = title
    old = bank_dict(obj)
    for key, value in changes.items(): setattr(obj, key, value)
    obj.version += 1
    log_action(db, user.id, "UPDATE", "BankAccount", obj.id, old, changes)
    db.commit(); db.refresh(obj); return bank_dict(obj)


@router.get("/bank-lines")
def list_bank_lines(bank_account: str | None = None, limit: int = Query(default=1000, ge=1, le=5000),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(BankLine).where(BankLine.is_deleted.is_(False))
    if bank_account:
        stmt = stmt.where(BankLine.bank_account == bank_account)
    return [bank_line_dict(x) for x in db.scalars(stmt.order_by(BankLine.occurred_at.desc()).limit(limit)).all()]


@router.post("/bank-lines", status_code=201)
def create_bank_line(data: BankLineIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    if data.debit_rial <= 0 and data.credit_rial <= 0:
        raise HTTPException(422, "مبلغ برداشت یا واریز را وارد کنید")
    require_bank_account(db, data.bank_account)
    obj = BankLine(id=str(uuid4()), bank_account=data.bank_account, occurred_at=data.occurred_at,
                   description=data.description, reference=data.reference, debit_rial=data.debit_rial,
                   credit_rial=data.credit_rial, title=data.title, reason=data.reason,
                   created_by=user.id, version=1)
    db.add(obj); db.flush()
    log_action(db, user.id, "CREATE", "BankLine", obj.id, new_value=bank_line_dict(obj))
    db.commit(); db.refresh(obj); return bank_line_dict(obj)


@router.patch("/bank-lines/{line_id}")
def update_bank_line(line_id: str, data: BankLineUpdate, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    obj = db.get(BankLine, line_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "ردیف صورتحساب یافت نشد")
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه ردیف", "server_version": obj.version})
    changes = data.model_dump(exclude_unset=True, exclude={"version"})
    if "bank_account" in changes:
        require_bank_account(db, changes["bank_account"])
    old = bank_line_dict(obj)
    for key, value in changes.items(): setattr(obj, key, value)
    if obj.debit_rial <= 0 and obj.credit_rial <= 0:
        raise HTTPException(422, "مبلغ برداشت یا واریز را وارد کنید")
    obj.version += 1
    log_action(db, user.id, "UPDATE", "BankLine", obj.id, old, changes)
    db.commit(); db.refresh(obj); return bank_line_dict(obj)


@router.delete("/bank-lines/{line_id}")
def delete_bank_line(line_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    obj = db.get(BankLine, line_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "ردیف صورتحساب یافت نشد")
    old = bank_line_dict(obj)
    obj.is_deleted = True; obj.version += 1
    log_action(db, user.id, "DELETE", "BankLine", obj.id, old, {"is_deleted": True})
    db.commit()
    return {"id": obj.id, "deleted": True, "audit_logged": True}


@router.get("/cases/{case_id}/expenses")
def list_expenses(case_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    case = get_case(db, case_id); require_case_access(user, case)
    return [expense_dict(x) for x in db.scalars(select(Expense).where(Expense.truck_case_id == case_id, Expense.is_deleted.is_(False)).order_by(Expense.occurred_at)).all()]


@router.post("/cases/{case_id}/attachments", status_code=201)
async def upload_attachment(case_id: str, file: UploadFile = File(...), expense_id: str | None = Form(default=None),
                           db: Session = Depends(get_db), user: User = Depends(require_roles(*ENTRY_ROLES))):
    case = get_case(db, case_id); can_edit_case(user, case)
    expense_id = expense_id or None
    if expense_id:
        exp = db.get(Expense, expense_id)
        if not exp or exp.is_deleted or exp.truck_case_id != case_id: raise HTTPException(422, "هزینه انتخاب‌شده متعلق به این پرونده نیست")
    ext = Path(file.filename or "").suffix.lower()
    allowed = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf"}
    if ext not in allowed: raise HTTPException(415, "فقط JPG، JPEG، PNG و PDF مجاز است")
    content = await file.read(settings.max_upload_bytes + 1)
    if not content: raise HTTPException(422, "فایل خالی است")
    if len(content) > settings.max_upload_bytes: raise HTTPException(413, "حجم فایل از حد مجاز بیشتر است")
    if ext in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"): raise HTTPException(415, "محتوای فایل با پسوند JPEG مطابقت ندارد")
    if ext == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"): raise HTTPException(415, "محتوای فایل PNG معتبر نیست")
    if ext == ".pdf" and not content.startswith(b"%PDF-"): raise HTTPException(415, "محتوای فایل PDF معتبر نیست")
    checksum = hashlib.sha256(content).hexdigest()
    # The same receipt may back several expenses of one case: a row is unique per
    # (case, expense, checksum). Re-uploading to the same target is an idempotent replay.
    duplicate = find_attachment(db, case_id, expense_id, checksum)
    if duplicate:
        return JSONResponse(status_code=200, content=attachment_response(duplicate, duplicate=True))
    # Stored names carry the Jalali upload date-time, the same pattern as backup files.
    stored_name = f"{file_stamp()}_{uuid4().hex[:12]}{ext}"
    folder = Path(settings.upload_dir) / case.case_number
    folder.mkdir(parents=True, exist_ok=True)
    (folder / stored_name).write_bytes(content)
    obj = Attachment(id=str(uuid4()), truck_case_id=case_id, expense_id=expense_id,
                     original_name=Path((file.filename or f"document{ext}").replace("\\", "/")).name[:255], stored_name=stored_name,
                     content_type=allowed[ext], size_bytes=len(content), checksum=checksum, uploaded_by=user.id, sync_status="SYNCED")
    try:
        with db.begin_nested():
            db.add(obj); db.flush()
    except IntegrityError:
        (folder / stored_name).unlink(missing_ok=True)
        duplicate = find_attachment(db, case_id, expense_id, checksum)
        if duplicate:
            return JSONResponse(status_code=200, content=attachment_response(duplicate, duplicate=True))
        raise HTTPException(409, "ثبت سند به علت تعارض هم‌زمان انجام نشد")
    log_action(db, user.id, "UPLOAD", "Attachment", obj.id, new_value={"case_id": case_id, "expense_id": expense_id, "checksum": checksum})
    db.commit(); db.refresh(obj)
    return attachment_response(obj)


def find_attachment(db: Session, case_id: str, expense_id: str | None, checksum: str) -> Attachment | None:
    stmt = select(Attachment).where(Attachment.truck_case_id == case_id, Attachment.checksum == checksum)
    stmt = stmt.where(Attachment.expense_id.is_(None) if expense_id is None else Attachment.expense_id == expense_id)
    return db.scalar(stmt)


def attachment_response(a: Attachment, duplicate: bool = False) -> dict:
    result = {"id": a.id, "truck_case_id": a.truck_case_id, "expense_id": a.expense_id, "original_name": a.original_name,
              "content_type": a.content_type, "size_bytes": a.size_bytes, "checksum": a.checksum,
              "sync_status": a.sync_status, "download_url": f"/api/attachments/{a.id}"}
    if duplicate:
        result["duplicate"] = True
    return result


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = db.get(Attachment, attachment_id)
    if not obj: raise HTTPException(404, "سند یافت نشد")
    case = get_case(db, obj.truck_case_id); require_case_access(user, case)
    path = Path(settings.upload_dir) / case.case_number / obj.stored_name
    if not path.is_file(): raise HTTPException(404, "فایل سند روی سرور موجود نیست")
    return FileResponse(path, media_type=obj.content_type, filename=obj.original_name,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/sync/bootstrap")
def sync_bootstrap(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    case_stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner),
                                          joinedload(TruckCase.expenses), joinedload(TruckCase.attachments))
    if user.role == "RECORDER": case_stmt = case_stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING":
        # An accountant only receives the trailers that were sent to their own inbox.
        mine = select(ExportBatchItem.truck_case_id).join(ExportBatch, ExportBatch.id == ExportBatchItem.export_batch_id).where(ExportBatch.recipient_id == user.id)
        case_stmt = case_stmt.where(TruckCase.id.in_(mine))
    if settings.single_user_mode:
        # One database, one user, no device copy to keep in step: every unfinished trailer is always listed
        # and the most recent finished ones fill the rest, instead of cutting the whole list at 500.
        open_rows = db.scalars(case_stmt.where(TruckCase.status.in_(single_user.UNFINISHED_STATUSES))
                               .order_by(TruckCase.entry_at.desc())).unique().all()
        done_rows = db.scalars(case_stmt.where(TruckCase.status.notin_(single_user.UNFINISHED_STATUSES))
                               .order_by(TruckCase.entry_at.desc()).limit(single_user.FINISHED_CASES_IN_LIST)).unique().all()
        case_rows = sorted([*open_rows, *done_rows], key=lambda c: c.entry_at, reverse=True)
    else:
        case_rows = db.scalars(case_stmt.order_by(TruckCase.entry_at.desc()).limit(500)).unique().all()
    case_ids = [c.id for c in case_rows]
    active_expenses = db.scalars(select(Expense).where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))).all() if case_ids else []
    receipt_totals = dict(db.execute(select(Receipt.truck_case_id, func.sum(Receipt.amount_rial))
                                     .where(Receipt.truck_case_id.in_(case_ids), Receipt.is_deleted.is_(False))
                                     .group_by(Receipt.truck_case_id)).all()) if case_ids else {}
    attachment_rows = db.scalars(select(Attachment).where(Attachment.truck_case_id.in_(case_ids))).all() if case_ids else []
    driver_rows = db.scalars(select(Driver).order_by(Driver.full_name)).all()
    owner_rows = db.scalars(select(CargoOwner).order_by(CargoOwner.name)).all()
    category_rows = db.scalars(select(ExpenseCategory).where(ExpenseCategory.is_active.is_(True)).order_by(ExpenseCategory.sort_order)).all()
    case_items = []
    for c in case_rows:
        item = case_dict(c)
        receipts_total = int(receipt_totals.get(c.id, 0) or 0)
        item["total_receipts_rial"] = receipts_total
        item["balance_rial"] = item["total_expenses_rial"] - receipts_total
        case_items.append(item)
    return {
        "cases": case_items,
        # Trailers removed after an approved deletion request, so devices drop their cached copy.
        "deleted_case_ids": list(db.scalars(select(CaseDeletionRequest.truck_case_id).where(CaseDeletionRequest.status == "APPROVED")).all()),
        "drivers": [driver_dict(x) for x in driver_rows],
        "owners": [owner_dict(x) for x in owner_rows],
        "categories": [category_dict(x) for x in category_rows],
        "expenses": [expense_dict(x) for x in active_expenses],
        "attachments": [{"id": a.id, "truck_case_id": a.truck_case_id, "expense_id": a.expense_id,
                         "original_name": a.original_name, "content_type": a.content_type,
                         "size_bytes": a.size_bytes, "checksum": a.checksum, "uploaded_at": a.uploaded_at,
                         "sync_status": a.sync_status} for a in attachment_rows]
    }


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(TruckCase)
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    cases = db.scalars(stmt).all()
    today = datetime.now(app_tz()).date()
    return {"today_cases": sum(1 for c in cases if c.entry_at.astimezone(app_tz()).date() == today),
            "in_progress": sum(1 for c in cases if c.status in {"OPEN", "IN_PROGRESS"}),
            "ready_for_accounting": sum(1 for c in cases if c.status == "READY_FOR_ACCOUNTING"),
            "exported": sum(1 for c in cases if c.status in {"EXPORTED", "CLOSED"}),
            "pending_sync": None, "sync_note": "وضعیت صف همگام‌سازی فقط در هر دستگاه محلی محاسبه می‌شود."}


@router.get("/reports/expense-summary")
def expense_summary(from_date: datetime | None = None, to_date: datetime | None = None,
                    group_by: str = Query(default="category", pattern="^(category|owner|type|user)$"),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(Expense).join(TruckCase, Expense.truck_case_id == TruckCase.id).where(Expense.is_deleted.is_(False))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    if from_date: stmt = stmt.where(Expense.occurred_at >= from_date)
    if to_date: stmt = stmt.where(Expense.occurred_at <= to_date)
    rows = db.scalars(stmt).all()
    grouped = {}
    for e in rows:
        case = db.get(TruckCase, e.truck_case_id)
        if group_by == "category": key = e.category_name_snapshot
        elif group_by == "type": key = e.expense_type_snapshot
        elif group_by == "user":
            creator = db.get(User, e.created_by) if e.created_by else None
            key = creator.full_name if creator else "کاربر حذف‌شده"
        else:
            owner = db.get(CargoOwner, case.cargo_owner_id) if case.cargo_owner_id else None
            key = owner.name if owner else "بدون صاحب بار"
        grouped[key] = grouped.get(key, 0) + e.amount_rial
    return [{"group": k, "amount_rial": v} for k, v in sorted(grouped.items())]


@router.get("/reports/owner-profit")
def owner_profit(from_date: datetime | None = None, to_date: datetime | None = None,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Profit per cargo owner: total receipts minus total expenses of the owner's cases."""
    stmt = select(TruckCase).options(joinedload(TruckCase.cargo_owner))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    if from_date: stmt = stmt.where(TruckCase.entry_at >= from_date)
    if to_date: stmt = stmt.where(TruckCase.entry_at <= to_date)
    cases = db.scalars(stmt).unique().all()
    case_ids = [c.id for c in cases]
    expense_totals = dict(db.execute(select(Expense.truck_case_id, func.sum(Expense.amount_rial))
                                     .where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))
                                     .group_by(Expense.truck_case_id)).all()) if case_ids else {}
    receipt_totals = dict(db.execute(select(Receipt.truck_case_id, func.sum(Receipt.amount_rial))
                                     .where(Receipt.truck_case_id.in_(case_ids), Receipt.is_deleted.is_(False))
                                     .group_by(Receipt.truck_case_id)).all()) if case_ids else {}
    grouped: dict[str, dict] = {}
    for c in cases:
        name = c.cargo_owner.name if c.cargo_owner else "بدون صاحب بار"
        item = grouped.setdefault(name, {"owner": name, "case_count": 0, "expenses_rial": 0, "receipts_rial": 0})
        item["case_count"] += 1
        item["expenses_rial"] += int(expense_totals.get(c.id, 0) or 0)
        item["receipts_rial"] += int(receipt_totals.get(c.id, 0) or 0)
    for item in grouped.values():
        item["profit_rial"] = item["receipts_rial"] - item["expenses_rial"]
    return sorted(grouped.values(), key=lambda x: x["profit_rial"], reverse=True)


@router.get("/reports/incomplete-documents")
def incomplete_documents(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    stmt = select(TruckCase).options(joinedload(TruckCase.expenses)).where(TruckCase.status.in_(["OPEN", "IN_PROGRESS", "READY_FOR_ACCOUNTING"]))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status == "READY_FOR_ACCOUNTING")
    cases = db.scalars(stmt).unique().all()
    result = []
    for c in cases:
        for e in c.expenses:
            if e.is_deleted: continue
            if e.requires_attachment_snapshot:
                count = db.scalar(select(func.count()).select_from(Attachment).where(Attachment.expense_id == e.id)) or 0
                if count == 0: result.append({"case_number": c.case_number, "expense_id": e.id, "category": e.category_name_snapshot, "amount_rial": e.amount_rial})
    return result


def _parse_report_case_ids(raw: str | None) -> list[str]:
    if not raw:
        return []
    ids: list[str] = []
    for value in raw.split(","):
        item = value.strip()
        if item and item not in ids:
            ids.append(item)
    if len(ids) > 500:
        raise HTTPException(422, "در هر گزارش حداکثر ۵۰۰ پرونده قابل انتخاب است")
    return ids


def _report_cases(db: Session, user: User, from_date: datetime | None, to_date: datetime | None, case_ids: list[str]):
    """Cases visible to this role in the date range; the recorder sees only their own cases."""
    stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    if from_date: stmt = stmt.where(TruckCase.entry_at >= from_date)
    if to_date: stmt = stmt.where(TruckCase.entry_at <= to_date)
    if case_ids: stmt = stmt.where(TruckCase.id.in_(case_ids))
    return db.scalars(stmt.order_by(TruckCase.entry_at.desc())).unique().all()


def _case_expenses(db: Session, case_ids: list[str]) -> dict[str, list[Expense]]:
    grouped: dict[str, list[Expense]] = {case_id: [] for case_id in case_ids}
    if not case_ids:
        return grouped
    rows = db.scalars(select(Expense).where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))
                      .order_by(Expense.occurred_at.asc())).all()
    for expense in rows:
        grouped.setdefault(expense.truck_case_id, []).append(expense)
    return grouped


def _report_case_item(case: TruckCase, expenses: list[Expense]) -> dict:
    items = [{"id": e.id, "category_name": e.category_name_snapshot or "", "expense_type": e.expense_type_snapshot,
              "amount_rial": e.amount_rial, "date_jalali": jalali_date(e.occurred_at),
              "time": local_time(e.occurred_at), "description": e.description or ""} for e in expenses]
    return {"id": case.id, "case_number": case.case_number, "tractor_plate": case.tractor_plate,
            "date_jalali": jalali_date(case.entry_at), "time": local_time(case.entry_at),
            "status": case.status, "driver_name": case.driver.full_name if case.driver else None,
            "owner_name": case.cargo_owner.name if case.cargo_owner else None,
            "declaration_number": case.declaration_number, "cargo_description": case.cargo_description,
            "notes": case.notes, "expense_count": len(items),
            "total_expenses_rial": sum(int(e.amount_rial or 0) for e in expenses), "expenses": items}


@router.get("/reports/cases")
def report_cases(from_date: datetime | None = None, to_date: datetime | None = None,
                 case_ids: str | None = Query(default=None), db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    cases = _report_cases(db, user, from_date, to_date, _parse_report_case_ids(case_ids))
    expenses = _case_expenses(db, [c.id for c in cases])
    return [_report_case_item(c, expenses.get(c.id, [])) for c in cases]


def _report_range_label(from_date: datetime | None, to_date: datetime | None) -> str:
    start = jalali_date(from_date) if from_date else None
    end = jalali_date(to_date) if to_date else None
    if start and end: return f"از {start} تا {end}"
    if start: return f"از {start}"
    if end: return f"تا {end}"
    return "همه تاریخ‌ها"


def _bank_report(db: Session, from_date: datetime | None, to_date: datetime | None, bank_account: str | None) -> dict:
    """Bank accounts summary and statement lines for a date range and optional account title."""
    all_accounts = db.scalars(select(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_title)).all()
    accounts = [b for b in all_accounts if not bank_account or b.account_title == bank_account]
    available = [{"id": b.id, "account_title": b.account_title, "bank_name": b.bank_name} for b in all_accounts]
    titles = [b.account_title for b in accounts]
    if not accounts:
        empty_totals = {key: 0 for key in ("opening_balance_rial", "period_credit_rial", "period_debit_rial",
                                           "closing_balance_rial", "balance_rial")}
        return {"available_accounts": available, "accounts": [], "lines": [], "totals": empty_totals}
    balances = bank_balances(db)

    # SQL filters the range; the Python pass computes the running balance from the full statement.
    period_stmt = select(BankLine.id).where(BankLine.is_deleted.is_(False), BankLine.bank_account.in_(titles))
    if from_date: period_stmt = period_stmt.where(BankLine.occurred_at >= from_date)
    if to_date: period_stmt = period_stmt.where(BankLine.occurred_at <= to_date)
    period_ids = set(db.scalars(period_stmt).all())
    all_lines = db.scalars(select(BankLine).where(BankLine.is_deleted.is_(False), BankLine.bank_account.in_(titles))
                           .order_by(BankLine.occurred_at, BankLine.created_at)).all()
    names = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    opening = {b.account_title: int(b.opening_balance_rial or 0) for b in accounts}
    running = dict(opening)
    period_credit = {title: 0 for title in titles}
    period_debit = {title: 0 for title in titles}
    closing_movements: dict[str, int] = {}
    for b in accounts:
        stmt = select(func.coalesce(func.sum(BankLine.credit_rial - BankLine.debit_rial), 0)).where(
            BankLine.is_deleted.is_(False), BankLine.bank_account == b.account_title)
        if to_date: stmt = stmt.where(BankLine.occurred_at <= to_date)
        closing_movements[b.account_title] = int(db.scalar(stmt) or 0)

    lines = []
    for line in all_lines:
        debit = int(line.debit_rial or 0); credit = int(line.credit_rial or 0)
        running[line.bank_account] = running.get(line.bank_account, opening.get(line.bank_account, 0)) + credit - debit
        if line.id not in period_ids:
            continue
        period_credit[line.bank_account] += credit
        period_debit[line.bank_account] += debit
        lines.append({"id": line.id, "bank_account": line.bank_account,
                      "date_jalali": jalali_date(line.occurred_at), "time": local_time(line.occurred_at),
                      "description": line.description, "reference": line.reference,
                      "debit_rial": debit, "credit_rial": credit, "title": line.title, "reason": line.reason,
                      "created_by_name": names.get(line.created_by), "balance_after_rial": running[line.bank_account]})

    account_items = []
    for b in accounts:
        opening_balance = opening[b.account_title]
        account_items.append({
            **bank_dict(b), "opening_balance_rial": opening_balance,
            "period_credit_rial": period_credit[b.account_title],
            "period_debit_rial": period_debit[b.account_title],
            "closing_balance_rial": opening_balance + closing_movements[b.account_title],
            "balance_rial": balances.get(b.account_title, opening_balance),
        })
    totals = {key: sum(int(a[key] or 0) for a in account_items) for key in
              ("opening_balance_rial", "period_credit_rial", "period_debit_rial", "closing_balance_rial", "balance_rial")}
    return {"available_accounts": available, "accounts": account_items, "lines": lines, "totals": totals}


@router.get("/reports/bank-accounts")
def report_bank_accounts(from_date: datetime | None = None, to_date: datetime | None = None,
                         bank_account: str | None = Query(default=None, max_length=120),
                         db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    return _bank_report(db, from_date, to_date, bank_account)


@router.get("/reports/bank-accounts/export.xlsx")
def export_bank_report_xlsx(from_date: datetime | None = None, to_date: datetime | None = None,
                            bank_account: str | None = Query(default=None, max_length=120),
                            db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    report = _bank_report(db, from_date, to_date, bank_account)
    wb = Workbook(); ws = wb.active; ws.title = "Accounts"
    ws.append(["account_id", "bank_name", "account_title", "account_number", "sheba", "card_number", "account_type",
               "holder_name", "branch", "opened_date_jalali", "opening_balance_rial", "opening_balance_usd",
               "period_credit_rial", "period_debit_rial", "closing_balance_rial", "balance_rial", "is_active", "note"])
    for a in report["accounts"]:
        ws.append([a["id"], safe_excel_text(a["bank_name"]), safe_excel_text(a["account_title"]),
                   safe_excel_text(a["account_number"]), safe_excel_text(a["sheba"]), safe_excel_text(a["card_number"]),
                   safe_excel_text(a["account_type"]), safe_excel_text(a["holder_name"]), safe_excel_text(a["branch"]),
                   a["opened_date_jalali"], a["opening_balance_rial"], as_float(a["opening_balance_usd"]),
                   a["period_credit_rial"], a["period_debit_rial"], a["closing_balance_rial"], a["balance_rial"],
                   "TRUE" if a["is_active"] else "FALSE", safe_excel_text(a["note"])])
    lines_ws = wb.create_sheet("BankLines")
    lines_ws.append(["line_id", "bank_account", "date_jalali", "time", "title", "description", "reference",
                     "debit_rial", "credit_rial", "balance_after_rial", "reason", "created_by"])
    for line in report["lines"]:
        lines_ws.append([line["id"], safe_excel_text(line["bank_account"]), line["date_jalali"], line["time"],
                         safe_excel_text(line["title"]), safe_excel_text(line["description"]), safe_excel_text(line["reference"]),
                         line["debit_rial"], line["credit_rial"], line["balance_after_rial"],
                         safe_excel_text(line["reason"]), safe_excel_text(line["created_by_name"])])
    _format_report_sheet(ws)
    _format_report_sheet(lines_ws)
    output = io.BytesIO(); wb.save(output); output.seek(0)
    filename = f"Gomrok-bank-accounts-{file_stamp()}.xlsx"
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/reports/bank-accounts/export.pdf")
def export_bank_report_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                           bank_account: str | None = Query(default=None, max_length=120),
                           db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    report = _bank_report(db, from_date, to_date, bank_account)
    if not report["accounts"]:
        raise HTTPException(404, "حساب بانکی برای گزارش یافت نشد")
    now = utcnow()
    prepared_at = f"{jalali_date(now)} {local_time(now)}"
    pdf = build_bank_report_pdf(report, _report_range_label(from_date, to_date), bank_account or "همه حساب‌ها", prepared_at)
    filename = f"Gomrok-bank-accounts-{file_stamp()}.pdf"
    return StreamingResponse(io.BytesIO(pdf), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/reports/export.pdf")
def export_report_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                      case_ids: str | None = Query(default=None), db: Session = Depends(get_db),
                      user: User = Depends(get_current_user)):
    cases = _report_cases(db, user, from_date, to_date, _parse_report_case_ids(case_ids))
    if not cases:
        raise HTTPException(404, "پرونده‌ای برای گزارش یافت نشد")
    expenses = _case_expenses(db, [c.id for c in cases])
    items = [_report_case_item(c, expenses.get(c.id, [])) for c in cases]
    range_label = _report_range_label(from_date, to_date)
    now = utcnow()
    prepared_at = f"{jalali_date(now)} {local_time(now)}"
    pdf = build_cases_report_pdf(items, range_label, prepared_at)
    filename = f"Gomrok-cases-{file_stamp()}.pdf"
    return StreamingResponse(io.BytesIO(pdf), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _format_report_sheet(ws) -> None:
    for cell in ws[1]: cell.font = Font(bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1E3A8A")
    apply_thousands_format(ws)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(max(max(len(str(c.value or "")) for c in col) + 2, 14), 48)


@router.get("/reports/export.xlsx")
def export_report_xlsx(report_type: str = Query(default="expenses", pattern="^(cases|expenses)$"),
                       from_date: datetime | None = None, to_date: datetime | None = None,
                       case_ids: str | None = Query(default=None),
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    wb = Workbook(); ws = wb.active
    if report_type == "cases":
        selected_ids = _parse_report_case_ids(case_ids)
        ws.title = "Trucks"
        ws.append(["case_id", "case_number", "tractor_plate", "entry_date_jalali", "entry_time", "declaration_number", "status", "created_by",
                   "driver_name", "cargo_owner", "expense_count", "total_expenses_rial"])
        cases = _report_cases(db, user, from_date, to_date, selected_ids)
        expenses_by_case = _case_expenses(db, [c.id for c in cases])
        for c in cases:
            c_expenses = expenses_by_case.get(c.id, [])
            ws.append([c.id, safe_excel_text(c.case_number), safe_excel_text(c.tractor_plate), jalali_date(c.entry_at), local_time(c.entry_at),
                       safe_excel_text(c.declaration_number), c.status, c.created_by,
                       safe_excel_text(c.driver.full_name if c.driver else None),
                       safe_excel_text(c.cargo_owner.name if c.cargo_owner else None),
                       len(c_expenses), sum(int(e.amount_rial or 0) for e in c_expenses)])
        expense_ws = wb.create_sheet("Expenses")
        expense_ws.append(["expense_id", "client_uuid", "case_id", "case_number", "tractor_plate", "expense_category", "expense_type",
                           "amount_rial", "date_jalali", "time", "description", "created_by"])
        for c in cases:
            for e in expenses_by_case.get(c.id, []):
                expense_ws.append([e.id, e.client_uuid, c.id, safe_excel_text(c.case_number), safe_excel_text(c.tractor_plate),
                                   safe_excel_text(e.category_name_snapshot), e.expense_type_snapshot, e.amount_rial,
                                   jalali_date(e.occurred_at), local_time(e.occurred_at), safe_excel_text(e.description), e.created_by])
        _format_report_sheet(ws)
        _format_report_sheet(expense_ws)
    else:
        ws.title = "Expenses"
        ws.append(["expense_id", "client_uuid", "case_id", "case_number", "tractor_plate", "expense_category", "expense_type", "amount_rial", "date_jalali", "time", "description", "created_by"])
        stmt = select(Expense).join(TruckCase, Expense.truck_case_id == TruckCase.id).where(Expense.is_deleted.is_(False))
        if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
        if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
        if from_date: stmt = stmt.where(Expense.occurred_at >= from_date)
        if to_date: stmt = stmt.where(Expense.occurred_at <= to_date)
        for e in db.scalars(stmt.order_by(Expense.occurred_at.desc())).all():
            c = db.get(TruckCase, e.truck_case_id)
            ws.append([e.id, e.client_uuid, c.id, safe_excel_text(c.case_number), safe_excel_text(c.tractor_plate), safe_excel_text(e.category_name_snapshot),
                       e.expense_type_snapshot, e.amount_rial, jalali_date(e.occurred_at), local_time(e.occurred_at), safe_excel_text(e.description), e.created_by])
        _format_report_sheet(ws)
    output = io.BytesIO(); wb.save(output); output.seek(0)
    filename = f"Gomrok-{report_type}-{file_stamp()}.xlsx"
    return StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/accounting/batches")
def list_batches(tag: str | None = Query(default=None, max_length=40), recipient_id: str | None = None,
                 db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    stmt = select(ExportBatch)
    if user.role == "ACCOUNTING":
        # Each accountant sees only their own inbox.
        stmt = stmt.where(ExportBatch.recipient_id == user.id)
    else:
        # A recorder sees only the batches they sent, like the accountant's own-inbox rule.
        if user.role == "RECORDER": stmt = stmt.where(ExportBatch.created_by == user.id)
        if recipient_id: stmt = stmt.where(ExportBatch.recipient_id == recipient_id)
    batches = db.scalars(stmt.order_by(ExportBatch.created_at.desc()).limit(200)).all()
    names = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    counts = dict(db.execute(select(ExportBatchItem.export_batch_id, func.count()).group_by(ExportBatchItem.export_batch_id)).all())
    result = [batch_summary(b, names, counts.get(b.id, 0)) for b in batches]
    if tag:
        result = [b for b in result if tag.strip() in b["tags"]]
    return result


def parse_tags(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw) if raw else []
        return [str(x) for x in value] if isinstance(value, list) else []
    except ValueError:
        return []


def clean_tags(values: list[str]) -> list[str]:
    out: list[str] = []
    for v in values:
        t = " ".join(str(v).split())[:40]
        if t and t not in out:
            out.append(t)
    if len(out) > 10:
        raise HTTPException(422, "حداکثر ۱۰ برچسب مجاز است")
    return out


def batch_summary(b: ExportBatch, names: dict, case_count: int) -> dict:
    return {"id": b.id, "batch_number": b.batch_number, "method": b.method, "status": b.status,
            "created_at": b.created_at, "delivered_at": b.delivered_at, "acknowledged_at": b.acknowledged_at,
            "recipient_id": b.recipient_id, "recipient_name": names.get(b.recipient_id), "sender_name": names.get(b.created_by),
            "tags": parse_tags(b.tags), "notes": b.notes, "case_count": case_count,
            "date_jalali": jalali_date(b.created_at), "time": local_time(b.created_at)}


def get_batch_for(db: Session, user: User, batch_id: str, lock: bool = False) -> ExportBatch:
    batch = db.get(ExportBatch, batch_id, with_for_update=lock)
    if (not batch or (user.role == "ACCOUNTING" and batch.recipient_id != user.id)
            or (user.role == "RECORDER" and batch.created_by != user.id)):
        raise HTTPException(404, "بسته ارسال یافت نشد")
    return batch


@router.get("/accounting/recipients")
def accounting_recipients(db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_SEND_ROLES))):
    if settings.single_user_mode:
        return [{"id": user.id, "full_name": user.full_name, "username": user.username, "user_code": user.user_code}]
    users = db.scalars(select(User).where(User.role == "ACCOUNTING", User.is_active.is_(True)).order_by(User.full_name)).all()
    return [{"id": u.id, "full_name": u.full_name, "username": u.username, "user_code": u.user_code} for u in users]


AMOUNT_COLUMN_HINTS = ("amount", "total", "size_bytes", "rial")


def apply_thousands_format(ws):
    """Show money/total columns grouped in threes with a comma (1,500,000) in Excel."""
    for index, header in enumerate(ws[1], start=1):
        name = str(header.value or "").lower()
        if any(hint in name for hint in AMOUNT_COLUMN_HINTS):
            for row in ws.iter_rows(min_row=2, min_col=index, max_col=index):
                for cell in row:
                    if isinstance(cell.value, (int, float)):
                        cell.number_format = "#,##0"


def safe_excel_text(value):
    if value is None:
        return None
    text = str(value).replace("\x00", "")
    if text[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + text
    return text


def write_bank_sheets(sheets: dict, db: Session) -> None:
    """Fill the Banks and BankLines sheets; both are account-wide, not per case."""
    for bank in db.scalars(select(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_title)).all():
        sheets["Banks"].append([bank.id, safe_excel_text(bank.bank_name), safe_excel_text(bank.account_title),
                                safe_excel_text(bank.account_number), safe_excel_text(bank.sheba), safe_excel_text(bank.card_number),
                                safe_excel_text(bank.account_type), safe_excel_text(bank.holder_name), safe_excel_text(bank.branch),
                                bank.opened_date_jalali, bank.opening_balance_rial, as_float(bank.opening_balance_usd),
                                "TRUE" if bank.is_active else "FALSE", safe_excel_text(bank.note)])
    for line in db.scalars(select(BankLine).where(BankLine.is_deleted.is_(False)).order_by(BankLine.occurred_at)).all():
        creator = db.get(User, line.created_by)
        sheets["BankLines"].append([line.id, safe_excel_text(line.bank_account), jalali_date(line.occurred_at),
                                    local_time(line.occurred_at), safe_excel_text(line.description), safe_excel_text(line.reference),
                                    line.debit_rial, line.credit_rial, safe_excel_text(line.title), safe_excel_text(line.reason),
                                    safe_excel_text(creator.full_name if creator else line.created_by)])


def make_workbook(cases: list[TruckCase], batch: ExportBatch, db: Session) -> tuple[bytes, list[dict], dict]:
    wb = Workbook()
    # Sheet order and columns follow the accounting app schema, so the workbook
    # opens in that app without adding any sheet or column.
    headers = {
      "Trucks": ["case_id", "case_number", "tractor_plate", "driver_name", "driver_mobile", "cargo_owner", "entry_date_jalali", "entry_time", "declaration_number", "cargo_description", "status", "cargo_type"],
      "Expenses": ["expense_id", "client_uuid", "case_id", "case_number", "tractor_plate", "expense_category", "expense_type", "amount_rial", "amount_usd", "date_jalali", "time", "description", "created_by", "bank_account", "cargo_owner"],
      "Receipts": ["receipt_id", "case_id", "case_number", "cargo_owner", "amount_rial", "amount_usd", "receipt_type", "bank_account", "date_jalali", "time", "description", "created_by"],
      "Banks": ["account_id", "bank_name", "account_title", "account_number", "sheba", "card_number", "account_type", "holder_name", "branch", "opened_date_jalali", "opening_balance_rial", "opening_balance_usd", "is_active", "note"],
      "BankLines": ["line_id", "bank_account", "date_jalali", "time", "description", "reference", "debit_rial", "credit_rial", "title", "reason", "created_by"],
      "Owners": ["owner_id", "owner_name", "mobile", "company", "address", "note"],
      "Summary": ["case_id", "case_number", "tractor_plate", "fixed_expenses_total", "variable_expenses_total", "total_expenses", "expense_count", "attachment_count", "receipts_total", "net_amount"],
      "Documents": ["attachment_id", "case_id", "expense_id", "original_filename", "export_filename", "content_type", "size_bytes"],
      "Export_Info": ["batch_number", "date_jalali", "time", "created_by", "case_count", "expense_count", "total_amount_rial"]}
    sheets = {name: (wb.active if name == "Trucks" else wb.create_sheet(name)) for name in headers}
    sheets["Trucks"].title = "Trucks"
    trucks, expenses_sheet = sheets["Trucks"], sheets["Expenses"]
    summary, documents = sheets["Summary"], sheets["Documents"]
    for name, ws in sheets.items():
        ws.append(headers[name]); ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
        for cell in ws[1]: cell.font = Font(bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1E3A8A"); cell.alignment = Alignment(horizontal="center")
    all_expenses = []; all_docs = []; manifest_files = []; fixed_total = variable_total = total = 0
    for case in cases:
        expenses = db.scalars(select(Expense).where(Expense.truck_case_id == case.id, Expense.is_deleted.is_(False))).all()
        attachments_all = db.scalars(select(Attachment).where(Attachment.truck_case_id == case.id)).all()
        active_expense_ids = {e.id for e in expenses}
        attachments = [a for a in attachments_all if a.expense_id is None or a.expense_id in active_expense_ids]
        driver = db.get(Driver, case.driver_id) if case.driver_id else None
        owner = db.get(CargoOwner, case.cargo_owner_id) if case.cargo_owner_id else None
        receipts = db.scalars(select(Receipt).where(Receipt.truck_case_id == case.id, Receipt.is_deleted.is_(False)).order_by(Receipt.occurred_at)).all()
        c_receipts = sum(r.amount_rial for r in receipts)
        trucks.append([case.id, safe_excel_text(case.case_number), safe_excel_text(case.tractor_plate), safe_excel_text(driver.full_name) if driver else None,
                    safe_excel_text(driver.mobile) if driver else None, safe_excel_text(owner.name) if owner else None, jalali_date(case.entry_at), local_time(case.entry_at),
                    safe_excel_text(case.declaration_number), safe_excel_text(case.cargo_description), case.status,
                    safe_excel_text(case.cargo_type)])
        c_fixed = sum(e.amount_rial for e in expenses if e.expense_type_snapshot == "FIXED")
        c_variable = sum(e.amount_rial for e in expenses if e.expense_type_snapshot == "VARIABLE")
        c_total = c_fixed + c_variable; fixed_total += c_fixed; variable_total += c_variable; total += c_total
        summary.append([case.id, safe_excel_text(case.case_number), safe_excel_text(case.tractor_plate), c_fixed, c_variable, c_total,
                        len(expenses), len(attachments), c_receipts, c_receipts - c_total])
        for r in receipts:
            receipt_creator = db.get(User, r.created_by)
            sheets["Receipts"].append([r.id, case.id, safe_excel_text(case.case_number), safe_excel_text(owner.name) if owner else None,
                                       r.amount_rial, as_float(r.amount_usd),
                                       safe_excel_text(r.receipt_type), safe_excel_text(r.bank_account),
                                       jalali_date(r.occurred_at), local_time(r.occurred_at), safe_excel_text(r.description),
                                       safe_excel_text(receipt_creator.full_name if receipt_creator else r.created_by)])
        for e in expenses:
            creator = db.get(User, e.created_by)
            expenses_sheet.append([e.id, e.client_uuid, case.id, safe_excel_text(case.case_number), safe_excel_text(case.tractor_plate), safe_excel_text(e.category_name_snapshot),
                        e.expense_type_snapshot, e.amount_rial, as_float(e.amount_usd),
                        jalali_date(e.occurred_at), local_time(e.occurred_at), safe_excel_text(e.description),
                        safe_excel_text(creator.full_name if creator else e.created_by), safe_excel_text(e.bank_account),
                        safe_excel_text(owner.name) if owner else None])
            all_expenses.append(e)
        for index, a in enumerate(attachments, start=1):
            path = Path(settings.upload_dir) / case.case_number / a.stored_name
            original_basename = Path(a.original_name.replace("\\", "/")).name
            unique_filename = f"{file_stamp(a.uploaded_at)}_{a.id[:8]}_{original_basename}"
            export_name = f"Documents/{case.case_number}/" + (f"TruckDocuments/{index:03d}_{unique_filename}" if not a.expense_id else f"{next((f'EXP-{i:04d}' for i, e in enumerate(expenses, 1) if e.id == a.expense_id), 'EXP-0000')}/{unique_filename}")
            documents.append([a.id, case.id, a.expense_id, safe_excel_text(a.original_name), safe_excel_text(export_name), a.content_type, a.size_bytes])
            all_docs.append({"attachment_id": a.id, "case_id": case.id, "expense_id": a.expense_id, "original_filename": a.original_name, "export_filename": export_name, "content_type": a.content_type, "size_bytes": a.size_bytes, "sha256": a.checksum})
            if path.is_file(): manifest_files.append((path, export_name))
    for owner in db.scalars(select(CargoOwner).order_by(CargoOwner.name)).all():
        sheets["Owners"].append([owner.id, safe_excel_text(owner.name), safe_excel_text(owner.mobile), None, None, safe_excel_text(owner.notes)])
    write_bank_sheets(sheets, db)
    creator = db.get(User, batch.created_by)
    sheets["Export_Info"].append([batch.batch_number, jalali_date(batch.created_at), local_time(batch.created_at), safe_excel_text(creator.full_name if creator else batch.created_by), len(cases), len(all_expenses), total])
    for ws in sheets.values():
        apply_thousands_format(ws)
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 2, 14), 48)
    output = io.BytesIO(); wb.save(output)
    manifest = {"schema_version": "1.1", "source": "GOMROK SOFT", "batch_number": batch.batch_number, "created_at": batch.created_at.isoformat(),
                "currency": "IRR", "case_count": len(cases), "expense_count": len(all_expenses), "total_amount_rial": total,
                "worksheets": headers, "workbook": "Accounting.xlsx",
                "cases": [{"id": c.id, "case_number": c.case_number, "tractor_plate": c.tractor_plate} for c in cases], "documents": all_docs}
    return output.getvalue(), manifest_files, manifest


def deliver_to_accounting_inbox(batch_number: str, archive_path: Path) -> None:
    """Copy a verified export ZIP into the shared accounting inbox. Never fails the export."""
    inbox_dir = Path(settings.accounting_inbox_dir)
    target = inbox_dir / f"{batch_number}.zip"
    temporary = inbox_dir / f".{batch_number}.{uuid4().hex}.tmp"
    try:
        inbox_dir.mkdir(parents=True, exist_ok=True)
        temporary.write_bytes(archive_path.read_bytes())
        os.replace(temporary, target)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        log.warning("accounting inbox delivery failed for %s: %s", batch_number, error)


@router.post("/accounting/export")
def create_export(
    data: ExportIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*ACCOUNTING_SEND_ROLES)),
):
    case_ids = data.case_ids
    recipient = db.get(User, data.recipient_id)
    own_inbox = settings.single_user_mode and recipient is not None and recipient.id == user.id
    if not recipient or not recipient.is_active or (recipient.role != "ACCOUNTING" and not own_inbox):
        raise HTTPException(422, "حسابدار گیرنده معتبر نیست")
    tags = clean_tags(data.tags)
    if len(case_ids) > 200:
        raise HTTPException(422, "در هر بسته حداکثر ۲۰۰ پرونده قابل ارسال است")
    if not case_ids:
        raise HTTPException(422, "حداقل یک پرونده انتخاب کنید")
    if len(set(case_ids)) != len(case_ids):
        raise HTTPException(422, "شناسه پرونده تکراری است")
    if idempotency_key and (len(idempotency_key) > 100 or not re.fullmatch(r"[A-Za-z0-9._:-]{8,100}", idempotency_key)):
        raise HTTPException(422, "کلید Idempotency نامعتبر است")

    if idempotency_key:
        # Serialize requests using the same idempotency key on PostgreSQL. The
        # database unique index remains the final guard; the advisory lock lets
        # a waiting retry observe and replay the first committed archive.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext(idempotency_key))))
        existing_batch = db.scalar(select(ExportBatch).where(ExportBatch.idempotency_key == idempotency_key))
        if existing_batch:
            if user.role == "RECORDER" and existing_batch.created_by != user.id:
                raise HTTPException(404, "بسته ارسال یافت نشد")
            previous_items = db.scalars(select(ExportBatchItem).where(ExportBatchItem.export_batch_id == existing_batch.id)).all()
            if set(x.truck_case_id for x in previous_items) != set(case_ids) or existing_batch.recipient_id != recipient.id:
                raise HTTPException(409, "این کلید Idempotency قبلاً برای مجموعه پرونده دیگری استفاده شده است")
            if not existing_batch.archive_path or not Path(existing_batch.archive_path).is_file():
                raise HTTPException(410, "بسته قبلی ثبت شده ولی فایل آن در مخزن خروجی موجود نیست؛ بازیابی پشتیبان لازم است")
            deliver_to_accounting_inbox(existing_batch.batch_number, Path(existing_batch.archive_path))
            return FileResponse(existing_batch.archive_path, media_type="application/zip", filename=f"{existing_batch.batch_number}.zip",
                                headers={"X-Export-Batch-Id": existing_batch.id, "X-Export-Batch-Number": existing_batch.batch_number,
                                         "X-Idempotent-Replay": "true", "X-Export-SHA256": existing_batch.archive_sha256 or ""})

    # Lock cases before checking status to make parallel export requests serialize on PostgreSQL.
    cases = db.scalars(select(TruckCase).where(TruckCase.id.in_(case_ids)).with_for_update()).all()
    if len(cases) != len(case_ids) or (user.role == "RECORDER" and any(c.created_by != user.id for c in cases)):
        raise HTTPException(404, "یک یا چند پرونده یافت نشد")
    invalid = [c.case_number for c in cases if c.status != "READY_FOR_ACCOUNTING"]
    if invalid:
        raise HTTPException(409, {"message": "فقط پرونده‌های آماده حسابداری قابل ارسال هستند", "cases": invalid})
    for case in cases:
        for attachment in db.scalars(select(Attachment).where(Attachment.truck_case_id == case.id)).all():
            stored_path = Path(settings.upload_dir) / case.case_number / attachment.stored_name
            if not stored_path.is_file():
                raise HTTPException(409, f"سند {attachment.original_name} روی سرور موجود نیست؛ بسته صادر نشد")

    batch_id = str(uuid4())
    batch_number = f"EX-{file_stamp()}-{batch_id[:6].upper()}"
    batch = ExportBatch(id=batch_id, batch_number=batch_number, method="ZIP", status="DELIVERED", created_by=user.id,
                        created_at=utcnow(), delivered_at=utcnow(), idempotency_key=idempotency_key,
                        recipient_id=recipient.id, tags=json.dumps(tags, ensure_ascii=False), notes=data.notes)
    db.add(batch)
    db.flush()
    for case in cases:
        db.add(ExportBatchItem(id=str(uuid4()), export_batch_id=batch.id, truck_case_id=case.id))

    xlsx, files, manifest = make_workbook(cases, batch, db)
    zip_buffer = io.BytesIO()
    folder = f"Accounting_Export_{file_stamp()}_{batch_id[:8]}"
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr(f"{folder}/Accounting.xlsx", xlsx)
        zf.writestr(f"{folder}/manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for path, archive_name in files:
            zf.write(path, f"{folder}/{archive_name}")
    archive_bytes = zip_buffer.getvalue()
    # Verify the ZIP before the business transaction is committed.
    with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as check_zip:
        bad_member = check_zip.testzip()
        if bad_member:
            raise HTTPException(500, f"اعتبارسنجی فایل خروجی ناموفق بود: {bad_member}")
    export_dir = Path(settings.export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    archive_path = export_dir / f"{batch_number}.zip"
    temporary_path = export_dir / f".{batch_number}.{uuid4().hex}.tmp"
    try:
        temporary_path.write_bytes(archive_bytes)
        os.replace(temporary_path, archive_path)
        batch.archive_path = str(archive_path)
        batch.archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
        for case in cases:
            old_status = case.status
            case.status = "EXPORTED"
            case.version += 1
            log_action(db, user.id, "EXPORTED", "TruckCase", case.id,
                       {"status": old_status}, {"status": "EXPORTED", "batch": batch_number})
        log_action(db, user.id, "CREATE_EXPORT", "ExportBatch", batch.id,
                   new_value={"batch_number": batch_number, "case_ids": case_ids, "sha256": batch.archive_sha256,
                                  "recipient_id": recipient.id, "tags": tags})
        db.commit()
    except Exception:
        db.rollback()
        temporary_path.unlink(missing_ok=True)
        archive_path.unlink(missing_ok=True)
        raise

    deliver_to_accounting_inbox(batch_number, archive_path)
    return FileResponse(str(archive_path), media_type="application/zip", filename=f"{batch_number}.zip",
                        headers={"X-Export-Batch-Id": batch.id, "X-Export-Batch-Number": batch_number,
                                 "X-Export-SHA256": batch.archive_sha256 or ""})


@router.get("/accounting/batches/{batch_id}")
def accounting_batch(batch_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    batch = get_batch_for(db, user, batch_id)
    items = db.scalars(select(ExportBatchItem).where(ExportBatchItem.export_batch_id == batch_id)).all()
    names = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    pending = {r.truck_case_id for r in db.scalars(select(CaseDeletionRequest).where(CaseDeletionRequest.status == "PENDING")).all()}
    cases = []
    for x in items:
        c = db.get(TruckCase, x.truck_case_id)
        if c:
            d = case_dict(get_case(db, c.id)); d["deletion_pending"] = c.id in pending
            d["bank_account"] = x.bank_account; cases.append(d)
    return {**batch_summary(batch, names, len(items)), "cases": cases}


@router.get("/accounting/batches/{batch_id}/download")
def download_accounting_batch(batch_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    batch = get_batch_for(db, user, batch_id)
    if not batch.archive_path or not Path(batch.archive_path).is_file():
        raise HTTPException(404, "فایل بسته در مخزن موجود نیست؛ بازیابی پشتیبان لازم است")
    return FileResponse(batch.archive_path, media_type="application/zip", filename=f"{batch.batch_number}.zip",
                        headers={"X-Export-Batch-Id": batch.id, "X-Export-Batch-Number": batch.batch_number,
                                 "X-Export-SHA256": batch.archive_sha256 or ""})


@router.post("/accounting/batches/{batch_id}/acknowledge")
def acknowledge_batch(batch_id: str, data: AckIn, db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    # Serialize acknowledgement of the same batch, and of batches that use the same bank accounts.
    batch = get_batch_for(db, user, batch_id, lock=True)
    if batch.status == "ACKNOWLEDGED": return {"status": batch.status, "acknowledged_at": batch.acknowledged_at}

    items_by_case = {x.truck_case_id: x for x in db.scalars(
        select(ExportBatchItem).where(ExportBatchItem.export_batch_id == batch.id)).all()}
    item_case_ids = list(items_by_case)
    cases = {c.id: c for c in db.scalars(select(TruckCase).where(TruckCase.id.in_(item_case_ids))).all()} if item_case_ids else {}
    expenses_by_case: dict[str, list[Expense]] = {}
    if item_case_ids:
        for exp in db.scalars(select(Expense).where(Expense.truck_case_id.in_(item_case_ids), Expense.is_deleted.is_(False))).all():
            expenses_by_case.setdefault(exp.truck_case_id, []).append(exp)
    totals = {cid: sum(e.amount_rial for e in expenses_by_case.get(cid, [])) for cid in cases}
    payable = {cid: total for cid, total in totals.items() if total > 0}

    payment_by_case: dict[str, str] = {}
    for payment in data.payments:
        title = payment.bank_account.strip()
        if not title:
            raise HTTPException(422, "حساب بانکی پرداخت را انتخاب کنید")
        if payment.case_id in payment_by_case:
            raise HTTPException(422, "برای هر تریلی فقط یک حساب بانکی انتخاب کنید")
        if payment.case_id not in cases:
            raise HTTPException(422, "پرونده انتخاب‌شده در این بسته نیست")
        payment_by_case[payment.case_id] = title
    missing = [cases[cid].case_number for cid in payable if cid not in payment_by_case]
    if missing:
        raise HTTPException(422, f"حساب بانکی پرداخت تریلی‌های زیر را انتخاب کنید: {'، '.join(missing)}")
    chosen = {cid: payment_by_case[cid] for cid in payable}

    titles = set(chosen.values())
    accounts = {b.account_title: b for b in db.scalars(
        select(BankAccount).where(BankAccount.account_title.in_(titles)).with_for_update()).all()} if titles else {}
    for title in titles:
        bank = accounts.get(title)
        if not bank:
            raise HTTPException(422, f"حساب بانکی «{title}» تعریف نشده است")
        if not bank.is_active:
            raise HTTPException(422, f"حساب بانکی «{title}» غیرفعال است")

    totals_by_bank: dict[str, int] = {}
    for cid, title in chosen.items():
        totals_by_bank[title] = totals_by_bank.get(title, 0) + payable[cid]
    balances = bank_balances(db)
    shortfalls = [(title, amount, balances.get(title, 0)) for title, amount in totals_by_bank.items()
                  if balances.get(title, 0) < amount]
    if shortfalls:
        details = "؛ ".join(f"حساب «{title}»: مانده {balance:,} ریال، مبلغ پرداخت {amount:,} ریال"
                            for title, amount, balance in shortfalls)
        raise HTTPException(409, f"با تأیید این بسته مانده بانک منفی می‌شود. {details}")

    now = utcnow()
    payments_out = []
    for cid, title in chosen.items():
        case = cases[cid]; amount = payable[cid]
        db.add(BankLine(id=str(uuid4()), bank_account=title, occurred_at=now,
                        description=f"پرداخت هزینه تریلی {case.case_number} - بسته {batch.batch_number}",
                        reference=batch.batch_number, debit_rial=amount, credit_rial=0,
                        title="پرداخت هزینه تریلی", created_by=user.id, version=1))
        items_by_case[cid].bank_account = title
        for exp in expenses_by_case.get(cid, []):
            if exp.bank_account != title:
                exp.bank_account = title
                exp.version += 1
        payments_out.append({"case_id": cid, "case_number": case.case_number, "bank_account": title, "amount_rial": amount})
    old_status = batch.status
    batch.status = "ACKNOWLEDGED"; batch.acknowledged_at = now; batch.notes = data.notes
    log_action(db, user.id, "ACCOUNTING_ACK", "ExportBatch", batch.id, {"status": old_status},
               {"status": "ACKNOWLEDGED", "notes": data.notes, "payments": payments_out})
    db.commit()
    return {"status": batch.status, "acknowledged_at": batch.acknowledged_at, "payments": payments_out}


def deletion_dict(r: CaseDeletionRequest, names: dict) -> dict:
    return {"id": r.id, "truck_case_id": r.truck_case_id, "case_number": r.case_number, "tractor_plate": r.tractor_plate,
            "batch_id": r.batch_id, "requested_by": r.requested_by, "requested_by_name": names.get(r.requested_by),
            "reason": r.reason, "status": r.status, "decided_by_name": names.get(r.decided_by), "decision_note": r.decision_note,
            "created_at": r.created_at, "decided_at": r.decided_at,
            "date_jalali": jalali_date(r.created_at), "time": local_time(r.created_at)}


@router.post("/cases/{case_id}/deletion-requests", status_code=201)
def request_case_deletion(case_id: str, data: DeletionRequestIn, db: Session = Depends(get_db),
                          user: User = Depends(require_roles("ACCOUNTING", "ADMIN"))):
    case = db.get(TruckCase, case_id)
    if not case:
        raise HTTPException(404, "پرونده یافت نشد")
    if user.role == "ACCOUNTING":
        # Accountants may only ask about trailers that were sent to their own inbox.
        owned = db.scalar(select(ExportBatchItem.id).join(ExportBatch, ExportBatch.id == ExportBatchItem.export_batch_id)
                          .where(ExportBatchItem.truck_case_id == case_id, ExportBatch.recipient_id == user.id))
        if not owned:
            raise HTTPException(404, "پرونده یافت نشد")
    if db.scalar(select(CaseDeletionRequest.id).where(CaseDeletionRequest.truck_case_id == case_id, CaseDeletionRequest.status == "PENDING")):
        raise HTTPException(409, "درخواست حذف این تریلی قبلاً ثبت شده و منتظر تأیید مدیر است")
    req = CaseDeletionRequest(id=str(uuid4()), truck_case_id=case.id, case_number=case.case_number, tractor_plate=case.tractor_plate,
                              batch_id=data.batch_id, requested_by=user.id, reason=data.reason.strip(), status="PENDING", created_at=utcnow())
    db.add(req)
    log_action(db, user.id, "REQUEST_DELETE", "TruckCase", case.id, new_value={"request_id": req.id, "reason": req.reason})
    db.commit()
    return deletion_dict(req, {user.id: user.full_name})


@router.get("/deletion-requests")
def list_deletion_requests(status_filter: str | None = Query(default=None, alias="status"), db: Session = Depends(get_db),
                           user: User = Depends(require_roles("ACCOUNTING", "ADMIN"))):
    stmt = select(CaseDeletionRequest)
    if user.role == "ACCOUNTING":
        stmt = stmt.where(CaseDeletionRequest.requested_by == user.id)
    if status_filter:
        stmt = stmt.where(CaseDeletionRequest.status == status_filter)
    names = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    return [deletion_dict(r, names) for r in db.scalars(stmt.order_by(CaseDeletionRequest.created_at.desc()).limit(300)).all()]


def delete_case_completely(db: Session, case: TruckCase) -> list[Path]:
    """Remove a trailer case with its expenses, documents and batch links; returns the files to unlink after commit."""
    attachments = db.scalars(select(Attachment).where(Attachment.truck_case_id == case.id)).all()
    files = [Path(settings.upload_dir) / case.case_number / a.stored_name for a in attachments]
    for a in attachments:
        db.delete(a)
    db.flush()
    for e in db.scalars(select(Expense).where(Expense.truck_case_id == case.id)).all():
        db.delete(e)
    for r in db.scalars(select(Receipt).where(Receipt.truck_case_id == case.id)).all():
        db.delete(r)
    for item in db.scalars(select(ExportBatchItem).where(ExportBatchItem.truck_case_id == case.id)).all():
        db.delete(item)
    db.flush()
    db.delete(case)
    return files


@router.post("/cases/{case_id}/delete-now")
def delete_case_now(case_id: str, data: DeletionRequestIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Single-user edition: the owner deletes a trailer directly (with a reason) instead of request + approval.

    A completed deletion request row is still written so the audit trail and the device cache cleanup
    (deleted_case_ids) work exactly as for the approval flow.
    """
    single_user.require_single_user()
    case = db.get(TruckCase, case_id)
    if not case:
        raise HTTPException(404, "پرونده یافت نشد")
    snapshot = {"case_number": case.case_number, "tractor_plate": case.tractor_plate, "status": case.status}
    now = utcnow()
    req = CaseDeletionRequest(id=str(uuid4()), truck_case_id=case.id, case_number=case.case_number, tractor_plate=case.tractor_plate,
                              batch_id=data.batch_id, requested_by=user.id, reason=data.reason.strip(), status="APPROVED",
                              decided_by=user.id, decided_at=now, decision_note="حذف مستقیم توسط مالک", created_at=now)
    db.add(req)
    for pending in db.scalars(select(CaseDeletionRequest).where(CaseDeletionRequest.truck_case_id == case.id,
                                                                CaseDeletionRequest.status == "PENDING")).all():
        pending.status = "APPROVED"; pending.decided_by = user.id; pending.decided_at = now
        pending.decision_note = "همراه حذف مستقیم پرونده"
    files = delete_case_completely(db, case)
    log_action(db, user.id, "DELETE_CASE", "TruckCase", req.truck_case_id, old_value=snapshot,
               new_value={"request_id": req.id, "direct": True, "reason": req.reason})
    db.commit()
    for f in files:
        f.unlink(missing_ok=True)
    return deletion_dict(req, {user.id: user.full_name})


@router.post("/deletion-requests/{request_id}/decide")
def decide_deletion_request(request_id: str, data: DeletionDecisionIn, db: Session = Depends(get_db),
                            user: User = Depends(require_roles(*ADMIN_ROLES))):
    req = db.get(CaseDeletionRequest, request_id)
    if not req:
        raise HTTPException(404, "درخواست یافت نشد")
    if req.status != "PENDING":
        raise HTTPException(409, "این درخواست قبلاً بررسی شده است")
    req.decided_by = user.id; req.decided_at = utcnow(); req.decision_note = data.note
    files: list[Path] = []
    if data.approve:
        case = db.get(TruckCase, req.truck_case_id)
        if case:
            snapshot = {"case_number": case.case_number, "tractor_plate": case.tractor_plate, "status": case.status}
            files = delete_case_completely(db, case)
            log_action(db, user.id, "DELETE_CASE", "TruckCase", req.truck_case_id, old_value=snapshot,
                       new_value={"request_id": req.id, "requested_by": req.requested_by})
        req.status = "APPROVED"
    else:
        req.status = "REJECTED"
        log_action(db, user.id, "REJECT_DELETE", "TruckCase", req.truck_case_id, new_value={"request_id": req.id, "note": data.note})
    db.commit()
    for f in files:
        f.unlink(missing_ok=True)
    names = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    return deletion_dict(req, names)


def _audit_query(entity_type=None, entity_id=None, action=None, from_date=None, to_date=None):
    stmt = select(AuditLog)
    if entity_type: stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id: stmt = stmt.where(AuditLog.entity_id == entity_id)
    if action: stmt = stmt.where(AuditLog.action == action)
    if from_date: stmt = stmt.where(AuditLog.created_at >= from_date)
    if to_date: stmt = stmt.where(AuditLog.created_at <= to_date)
    return stmt


@router.get("/audit-logs")
def audit_logs(entity_type: str | None = None, entity_id: str | None = None, action: str | None = None,
              from_date: datetime | None = None, to_date: datetime | None = None,
              limit: int = Query(default=100, ge=1, le=500),
              db: Session = Depends(get_db), user: User = Depends(require_roles(*MANAGER_ROLES))):
    stmt = _audit_query(entity_type, entity_id, action, from_date, to_date)
    names = {u.id: (u.username, u.full_name) for u in db.scalars(select(User)).all()}
    return [{"id": a.id, "user_id": a.user_id, "username": names.get(a.user_id, (None, None))[0],
             "full_name": names.get(a.user_id, (None, None))[1], "action": a.action, "entity_type": a.entity_type,
             "entity_id": a.entity_id, "old_value": a.old_value, "new_value": a.new_value,
             "created_at": a.created_at, "date_jalali": jalali_date(a.created_at), "time": local_time(a.created_at),
             "device_id": a.device_id} for a in db.scalars(stmt.order_by(AuditLog.created_at.desc()).limit(limit)).all()]


@router.get("/audit-logs/retention")
def read_audit_retention(db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """The stored retention window and how many rows are already older than it."""
    return {"settings": get_retention(db), "status": retention_status(db)}


@router.put("/audit-logs/retention")
def update_audit_retention(data: AuditRetentionIn, db: Session = Depends(get_db),
                           user: User = Depends(require_roles(*ADMIN_ROLES))):
    old = get_retention(db)
    cfg = save_retention(db, data.retention_days)
    log_action(db, user.id, "UPDATE_AUDIT_RETENTION", "AppSetting", "audit_retention", old, cfg)
    db.commit()
    return {"settings": cfg, "status": retention_status(db)}


@router.get("/audit-logs/export")
def export_audit_logs(export_format: str = Query(default="csv", alias="format", pattern="^(csv|json)$"),
                      entity_type: str | None = None, entity_id: str | None = None, action: str | None = None,
                      from_date: datetime | None = None, to_date: datetime | None = None,
                      db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Download the matching audit rows as CSV (Excel-friendly) or JSON.

    The export is a read, but it is itself recorded in the audit log so the archive
    of the audit trail also has an audit trail.
    """
    stmt = _audit_query(entity_type, entity_id, action, from_date, to_date)
    names = {u.id: (u.username, u.full_name) for u in db.scalars(select(User)).all()}
    records = [{"id": a.id, "created_at": a.created_at.isoformat(), "user_id": a.user_id,
                "username": names.get(a.user_id, (None, None))[0], "full_name": names.get(a.user_id, (None, None))[1],
                "action": a.action, "entity_type": a.entity_type, "entity_id": a.entity_id,
                "old_value": a.old_value, "new_value": a.new_value, "device_id": a.device_id}
               for a in db.scalars(stmt.order_by(AuditLog.created_at.asc())).all()]
    stamp = file_stamp()
    if export_format == "json":
        data = json.dumps(records, ensure_ascii=False, indent=1).encode("utf-8")
        name, media = f"Gomrok-Audit-{stamp}.json", "application/json"
    else:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["زمان", "کاربر", "نام کامل", "رویداد", "بخش", "شناسه رکورد",
                         "مقدار قبلی", "مقدار جدید", "دستگاه", "شناسه لاگ"])
        for r in records:
            writer.writerow([r["created_at"], r["username"] or "", r["full_name"] or "", r["action"],
                             r["entity_type"], r["entity_id"], r["old_value"] or "", r["new_value"] or "",
                             r["device_id"] or "", r["id"]])
        # The BOM makes Excel open Persian text in the correct encoding.
        data = ("\ufeff" + buffer.getvalue()).encode("utf-8")
        name, media = f"Gomrok-Audit-{stamp}.csv", "text/csv; charset=utf-8"
    log_action(db, user.id, "EXPORT_AUDIT", "AuditLog", "export", new_value={
        "file": name, "format": export_format, "rows": len(records),
        "from": from_date.isoformat() if from_date else None, "to": to_date.isoformat() if to_date else None})
    db.commit()
    return StreamingResponse(io.BytesIO(data), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})
