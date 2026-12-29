from __future__ import annotations
import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import tempfile
from collections import Counter
from app.services.jalali import app_tz
import zipfile
from datetime import datetime, timezone, timedelta
import jwt
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, Request, Header
from pydantic import ValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse, FileResponse, JSONResponse, Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.data_source import AxDataSource, StrRef
from openpyxl.chart.series import SeriesLabel
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Font, PatternFill, Alignment
from sqlalchemy import select, or_, and_, func, delete, case as sql_case, literal
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.client_ip import client_ip as resolve_client_ip
from app.core.config import settings
from app.core.security import (get_current_user, require_roles, hash_password, verify_password,
                               create_access_token, require_case_access, new_refresh_token, refresh_token_hash)
from app.db.session import get_db
from app.models import (User, UserSession, Driver, CargoOwner, TruckCase, ExpenseCategory, Expense, Receipt,
                        BankAccount, BankLine, BankReconciliation, Attachment, ExportBatch, ExportBatchItem, ExportJob, CaseDeletionRequest, AuditLog,
                        ReceivableFollowUp, LoginThrottle, AppSetting, SavedSearchFilter, utcnow)
from app.schemas import (ExportIn, DeletionRequestIn, DeletionDecisionIn, BackupSettingsIn, AuditRetentionIn, ClientErrorIn, ErrorResolveIn, LoginIn, UserCreate, UserUpdate, DriverIn, OwnerIn, CaseIn, CaseUpdate,
                         CategoryIn, ExpenseIn, ExpenseUpdate, ReceiptIn, ReceiptUpdate, BankIn, BankUpdate, BankLineIn, BankLineUpdate,
                         BankLineImportCommit, BankReconcileManualIn, StatusIn, AckIn, TransferSendIn, TransferAckIn, RefreshIn, DriverUpdate, OwnerUpdate,
                         PasswordChangeIn, ModulesIn, SingleUserLockIn, ReceivableFollowUpIn,
                         SearchFiltersIn, SavedSearchFilterIn, SystemLabelsIn)
from app.services.jalali import (jalali_date, local_time, file_stamp, sql_bound, stored_jalali_date, stored_local,
                                  stored_local_time)
from app.services.audit import current_device_id, log_action
from app.services.backup import (build_backup, get_backup_settings, save_backup_settings, list_backups,
                                 backup_folder, backup_scope, mirror_folder, save_backup_to_folder, last_auto_mirror_saved,
                                 read_backup_from_folder, restore_backup, BackupRestoreError, effective_backup_password)
from app.services.errors import (error_group_dict, get_error_group, list_error_groups, record_error,
                                 resolve_error_group, slowest_requests)
from app.services.audit_retention import get_retention, retention_status, save_retention
from app.services.serials import next_case_number
from app.services.reports_pdf import (build_bank_reconciliation_pdf, build_bank_report_pdf, build_case_breakdown_pdf,
                                      build_case_profit_pdf, build_cases_report_pdf, build_dashboard_pdf,
                                      build_data_health_pdf, build_expense_summary_pdf, build_incomplete_documents_pdf,
                                      build_owner_profit_pdf, build_receivables_aging_pdf)
from app.services import single_user, tenancy
from app.services.tenancy import (DEFAULT_SYSTEM_ID, tenant_context, tenant_upload_dir, tenant_export_dir,
                                  tenant_inbox_dir)
from app.services.receivables_aging import BUCKET_COLUMNS, DUE_DAYS, build_receivables_aging
from app.services.receivables_followup import (FOLLOWUP_STATUS_PATTERN, TARGET_CASE, TARGET_OWNER,
                                               followup_fields)
from app.services.case_profit import build_case_profit
from app.services.case_breakdown import (BREAKDOWN_DIMENSION_PATTERN, BREAKDOWN_DIMENSIONS, build_case_breakdown,
                                          build_case_breakdown_from_groups)
from app.services.dashboard import (CARD_SPECS, build_dashboard, build_dashboard_from_aggregates, dashboard_periods)
from app.services.bank_import import (SUPPORTED_BANK_IMPORT_FORMATS, BankFileTypeError, BankImportError,
                                     parse_statement, row_fingerprint)
from app.services.bank_reconcile import (auto_match_reconciliations, build_reconciliation_report,
                                         manual_match_reconciliation, payment_case_number,
                                         unmatch_reconciliation)
from app.services.health import check_data_health, fix_simple_health_issues
from app.services.global_search import (SearchValidationError, delete_saved_filter, run_global_search,
                                        save_saved_filter, saved_filter_dict)
from app.services.report_limits import enforce_report_limit, report_max_rows, validate_report_range
from app.services.summaries import cached_summary
from app.services.labels import (ensure_system_labels, labels_payload, load_labels, localize_text,
                                 save_system_labels, use_labels)
from app.services.jobs import enqueue_job, job_dict
from app.services.upload_guard import (ALLOWED_ATTACHMENT_TYPES, read_upload_limited, safe_join,
                                       sanitize_filename, validate_attachment_content)
from app.api.pagination import page_result, page_window

router = APIRouter()
log = logging.getLogger("gomrok")
ADMIN_ROLES = ("ADMIN",)
MANAGER_ROLES = ("ADMIN", "OPERATIONS_MANAGER")
ACCOUNTING_SEND_ROLES = (*MANAGER_ROLES, "RECORDER")
ACCOUNTING_INBOX_ROLES = (*ACCOUNTING_SEND_ROLES, "ACCOUNTING")
BANK_ROLES = (*MANAGER_ROLES, "ACCOUNTING")
ENTRY_ROLES = (*BANK_ROLES, "RECORDER")
FOLLOWUP_ROLES = (*MANAGER_ROLES, "ACCOUNTING")
CASE_READ_ROLES = ("ADMIN", "OPERATIONS_MANAGER", "ACCOUNTING", "RECORDER")
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_csv_cell(value):
    """Neutralize spreadsheet formulas in CSV exports (Excel opens these files)."""
    if value is None:
        return ""
    text = str(value).replace("\x00", "")
    return "'" + text if text[:1] in CSV_FORMULA_PREFIXES else text


def _backup_password(query_password: str | None, header_password: str | None) -> str | None:
    value = header_password if header_password is not None else query_password
    if value is not None and len(value) > 200:
        raise HTTPException(422, "رمز عبور فایل پشتیبان طولانی است")
    return value or None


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
# Sub-sections inside modules for per-user visibility; keep in sync with frontend services/modules.ts.
SUB_MODULE_KEYS = (
    "dashboard:summary", "dashboard:trend", "dashboard:stalled", "dashboard:recent",
    "dashboard:debtors", "dashboard:shortcuts",
    "expense:breakdown", "receipt:history",
    "banks:accounts", "banks:lines", "banks:import",
    "accounting:send", "accounting:batches", "accounting:ack", "accounting:requests",
    "transfer:receive", "transfer:send",
    "reports:expenses", "reports:cases", "reports:owner-profit", "reports:incomplete",
    "reports:bank", "reports:reconciliation", "reports:health", "reports:aging",
    "reports:breakdown", "reports:profit",
)
ALL_MODULE_KEYS = MODULE_KEYS + SUB_MODULE_KEYS


def parse_modules(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
        return [x for x in value if x in ALL_MODULE_KEYS] if isinstance(value, list) else None
    except ValueError:
        return None


def encode_modules(values: list[str] | None) -> str | None:
    if values is None:
        return None
    bad = [x for x in values if x not in ALL_MODULE_KEYS]
    if bad:
        raise HTTPException(422, f"بخش نامعتبر: {', '.join(bad)}")
    return json.dumps(sorted(set(values)))


USER_CODE_ATTEMPTS = 4
USER_CODE_CONFLICT = "کد کاربر هم‌زمان تخصیص یافت؛ دوباره تلاش کنید"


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
            "title": line.title, "reason": line.reason, "created_by": line.created_by, "version": line.version,
            "trailer_payment": _is_trailer_payment_line(line)}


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


def ensure_sent_case_editable(user: User, case: TruckCase) -> None:
    """A locked (sent-to-PC) case is read-only for everyone except the operations manager."""
    if user.role != "OPERATIONS_MANAGER" and case.sent_to_pc:
        raise HTTPException(403, "این پرونده در بسته ارسال‌شده به رایانه است؛ فقط مدیر عملیات می‌تواند آن را تغییر دهد")


def ensure_sent_party_editable(db: Session, user: User, column, party_id: str, label: str) -> None:
    """A driver or cargo owner linked to a locked case cannot be changed except by the operations manager."""
    if user.role == "OPERATIONS_MANAGER":
        return
    linked = db.scalar(select(TruckCase.id).where(TruckCase.sent_to_pc.is_(True), column == party_id))
    if linked:
        raise HTTPException(403, f"این {label} در پرونده ارسال‌شده به رایانه استفاده شده است؛ فقط مدیر عملیات می‌تواند آن را تغییر دهد")


def can_edit_case(user: User, case: TruckCase):
    require_case_access(user, case)
    ensure_sent_case_editable(user, case)
    if case.status in {"READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"} and user.role not in MANAGER_ROLES and not (user.role == "ACCOUNTING" and case.status == "READY_FOR_ACCOUNTING"):
        raise HTTPException(409, "پرونده تأیید یا ارسال شده است؛ اصلاح فقط با مجوز مدیر عملیات مجاز است")


@router.get("/health")
def health():
    """Liveness: the process answers HTTP. It does not touch the database."""
    return {"status": "ok", "service": "gomrok-backend", "version": settings.app_version, "time": utcnow()}


def start_session(db: Session, user: User, request: Request, client_ip: str, auto: bool = False,
                  system: dict | None = None) -> dict:
    """Create a refresh-token session and return the token bundle (shared by password and local sign-in)."""
    system_info = system or getattr(request.state, "system", None) or tenancy.default_system_info()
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
    return {"access_token": create_access_token(user, session.id, system_info["id"]), "refresh_token": refresh,
            "token_type": "bearer", "expires_in": settings.access_token_minutes * 60,
            "refresh_expires_in": settings.refresh_token_days * 86400, "session_id": session.id,
            "user": user_dict(user), "system": tenancy.public_system_info(system_info)}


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
def login(data: LoginIn, request: Request):
    client_ip = resolve_client_ip(request)
    slug = (data.system or request.headers.get("X-System") or "").strip().lower()
    with tenant_context(slug or None, request) as (db, system):
        if settings.single_user_mode:
            owner = single_user.get_owner(db)
            if not owner or data.username != owner.username:
                raise HTTPException(401, "نام کاربری یا رمز عبور صحیح نیست")
        throttle_key = hashlib.sha256(f"{data.username}|{client_ip}|{system['id']}".encode("utf-8")).hexdigest()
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
        return start_session(db, user, request, client_ip, system=system)


@router.post("/auth/refresh")
def refresh_auth(data: RefreshIn, request: Request):
    slug = (data.system or request.headers.get("X-System") or "").strip().lower()
    with tenant_context(slug or None, request) as (db, system):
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
        return {"access_token": create_access_token(user, session.id, system["id"]), "refresh_token": rotated,
                "token_type": "bearer", "expires_in": settings.access_token_minutes * 60,
                "refresh_expires_in": settings.refresh_token_days * 86400, "session_id": session.id,
                "user": user_dict(user), "system": tenancy.public_system_info(system)}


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


@router.get("/system/labels")
def get_system_labels(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Editable titles of the current system; every system has its own values."""
    if ensure_system_labels(db):
        db.commit()
    return labels_payload(db)


@router.put("/system/labels")
def put_system_labels(data: SystemLabelsIn, db: Session = Depends(get_db),
                      user: User = Depends(require_roles("ADMIN", "OPERATIONS_MANAGER"))):
    """Change the titles of this system; the operations manager and system admin may edit them."""
    old = load_labels(db)
    updated = save_system_labels(db, data.labels, user.id)
    log_action(db, user.id, "UPDATE_SYSTEM_LABELS", "SystemLabel", db.info.get("system_id") or "labels", old, updated)
    db.commit()
    return {**labels_payload(db), "message": "عناوین ذخیره شد."}


@router.get("/admin/backup")
def admin_backup(password: str | None = Query(default=None, max_length=200),
                header_password: str | None = Header(default=None, alias="X-Backup-Password"),
                db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Full backup ZIP: every table as JSON plus the stored documents, named with a Jalali date-time.
    A given password (X-Backup-Password header or legacy query), otherwise BACKUP_ENCRYPTION_KEY,
    encrypts the ZIP with AES-256; production refuses an unencrypted backup."""
    password = effective_backup_password(_backup_password(password, header_password))
    name, data = build_backup(db, password=password)
    log_action(db, user.id, "BACKUP", "System", "backup", new_value={"file": name, "encrypted": bool(password)})
    db.commit()
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/settings/backup")
def read_backup_settings(db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    cfg = get_backup_settings(db)
    scope = backup_scope(db)
    return {"settings": {**cfg, "last_auto_mirror_saved": last_auto_mirror_saved(cfg, scope)},
            "backups": list_backups(cfg, scope)}


@router.put("/settings/backup")
def update_backup_settings(data: BackupSettingsIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    old = get_backup_settings(db)
    scope = backup_scope(db)
    values = data.model_dump()
    values["mirror_folder"] = values["mirror_folder"].strip()
    try:
        primary = backup_folder(values, scope)
        mirror = mirror_folder(values, scope)
    except OSError:
        raise HTTPException(422, "پوشه پشتیبان قابل ساخت یا نوشتن نیست؛ مسیر دیگری انتخاب کنید")
    if mirror and mirror.resolve() == primary.resolve():
        raise HTTPException(422, "پوشه دوم نباید با پوشه اصلی یکی باشد؛ مسیر دیگری انتخاب کنید")
    cfg = save_backup_settings(db, values)
    log_action(db, user.id, "UPDATE_BACKUP_SETTINGS", "AppSetting", "backup", old, cfg)
    db.commit()
    return {"settings": {**cfg, "last_auto_mirror_saved": last_auto_mirror_saved(cfg, scope)},
            "backups": list_backups(cfg, scope)}


@router.post("/admin/backups/run")
def run_backup_to_folder(password: str | None = Query(default=None, max_length=200),
                        header_password: str | None = Header(default=None, alias="X-Backup-Password"),
                        db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    password = _backup_password(password, header_password)
    try:
        result = save_backup_to_folder(db, password=password)
    except OSError:
        raise HTTPException(500, "ذخیره نسخه پشتیبان در پوشه انجام نشد؛ مسیر پوشه را در تنظیمات بررسی کنید")
    log_action(db, user.id, "BACKUP", "System", "backup", new_value={"file": result["name"], "folder": result["folder"], "encrypted": result["encrypted"]})
    db.commit()
    return {**result, "backups": list_backups(get_backup_settings(db), backup_scope(db))}


def _run_restore(db: Session, user: User, data: bytes, password: str | None) -> dict:
    # Backups created without an explicit password use BACKUP_ENCRYPTION_KEY in production.
    password = effective_backup_password(password)
    try:
        return restore_backup(db, data, password=password, actor=user)
    except BackupRestoreError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        log.exception("restoring backup failed")
        raise HTTPException(500, "بازیابی نسخه پشتیبان انجام نشد") from exc


@router.post("/admin/backup/restore")
async def restore_uploaded_backup(file: UploadFile = File(...),
                                  password: str | None = Query(default=None, max_length=200),
                                  form_password: str | None = Form(default=None, max_length=200),
                                  header_password: str | None = Header(default=None, alias="X-Backup-Password"),
                                  db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Restore the database(s), documents and exports of all systems in an uploaded backup ZIP."""
    data = await read_upload_limited(
        file, empty_message="فایل پشتیبان خالی است",
        too_large_message="حجم فایل پشتیبان بیش از حد مجاز است")
    effective = _backup_password(password or form_password, header_password)
    return _run_restore(db, user, data, effective)


def _restore_stored_backup(db: Session, user: User, filename: str, password: str | None) -> dict:
    _, data = read_backup_from_folder(db, filename or "")
    return _run_restore(db, user, data, password)


@router.post("/admin/backups/restore")
def restore_stored_backup(filename: str = Query(..., min_length=1, max_length=300),
                          password: str | None = Query(default=None, max_length=200),
                          header_password: str | None = Header(default=None, alias="X-Backup-Password"),
                          db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Restore one backup file already saved in this system's backup folder."""
    return _restore_stored_backup(db, user, filename, _backup_password(password, header_password))


@router.post("/admin/backups/{filename}/restore")
def restore_stored_backup_by_path(filename: str, password: str | None = Query(default=None, max_length=200),
                                  header_password: str | None = Header(default=None, alias="X-Backup-Password"),
                                  db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    return _restore_stored_backup(db, user, filename, _backup_password(password, header_password))


def _error_monitor_query(
        source: str | None = Query(default=None, pattern="^(server|app|sync|slow)$"),
        status: str | None = Query(default=None, pattern="^(open|resolved|all)$"),
        resolved: bool | None = Query(default=None),
        q: str | None = Query(default=None, max_length=200),
        user_name: str | None = Query(default=None, alias="user", max_length=80),
        device_id: str | None = Query(default=None, max_length=100),
        app_version: str | None = Query(default=None, max_length=40)) -> dict:
    if resolved is not None and status is None:
        status = "resolved" if resolved else "open"
    return {"source": source, "status": status or "all", "q": q, "username": user_name,
            "device_id": device_id, "app_version": app_version}


@router.get("/admin/errors")
def admin_errors(filters: dict = Depends(_error_monitor_query), limit: int = Query(100, ge=1, le=500),
                 db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Grouped errors with filters (source, open/resolved, user/device/version/text)."""
    return list_error_groups(db, **filters, limit=limit)


@router.get("/admin/errors/export")
def export_admin_errors(export_format: str = Query(default="csv", alias="format", pattern="^(csv|json)$"),
                        filters: dict = Depends(_error_monitor_query), db: Session = Depends(get_db),
                        user: User = Depends(require_roles(*ADMIN_ROLES))):
    records = list_error_groups(db, **filters, limit=5000)
    stamp = file_stamp()
    if export_format == "json":
        data = json.dumps(records, ensure_ascii=False, indent=1).encode("utf-8")
        name, media = f"Gomrok-Errors-{stamp}.json", "application/json"
    else:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["اولین مشاهده", "آخرین مشاهده", "منبع", "کد پیگیری", "تعداد تکرار", "وضعیت",
                         "آخرین کاربر", "دستگاه", "نسخه برنامه", "سیستم", "مسیر", "پیام", "یادداشت رفع"])
        for item in records:
            writer.writerow([safe_csv_cell(item["first_seen_at"] or ""), safe_csv_cell(item["last_seen_at"] or ""),
                             safe_csv_cell(item["source"]), safe_csv_cell(item["last_ref"] or ""), item["occurrence_count"],
                             "رفع شد" if item["resolved"] else "باز", safe_csv_cell(item["last_user"] or ""),
                             safe_csv_cell(item["last_device_id"] or ""), safe_csv_cell(item["last_app_version"] or ""),
                             safe_csv_cell(item["last_system_info"] or ""), safe_csv_cell(item["path"] or ""),
                             safe_csv_cell(item["message"]), safe_csv_cell(item["resolution_note"] or "")])
        data = ("﻿" + buffer.getvalue()).encode("utf-8")
        name, media = f"Gomrok-Errors-{stamp}.csv", "text/csv; charset=utf-8"
    return _bytes_file_response(data, media, name, ".json" if export_format == "json" else ".csv")


@router.get("/admin/errors/slowest")
def admin_slowest_requests(limit: int = Query(20, ge=1, le=100),
                           hours: int | None = Query(default=24, ge=1, le=720),
                           min_duration_ms: int | None = Query(default=None, ge=0),
                           db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    """Ranked slowest API requests recorded by the slow-request monitor."""
    return slowest_requests(db, limit=limit, hours=hours, min_duration_ms=min_duration_ms)


@router.get("/admin/errors/{group_id}")
def admin_error_detail(group_id: str, events_limit: int = Query(100, ge=1, le=500),
                       db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    item = get_error_group(db, group_id, events_limit=events_limit)
    if item is None:
        raise HTTPException(404, "گروه خطا یافت نشد")
    return item


@router.post("/admin/errors/{group_id}/resolve")
def resolve_admin_error(group_id: str, data: ErrorResolveIn | None = None, db: Session = Depends(get_db),
                        user: User = Depends(require_roles(*ADMIN_ROLES))):
    payload = data or ErrorResolveIn()
    result = resolve_error_group(db, group_id, resolved=payload.resolved, actor_id=user.id, note=payload.note)
    if result is None:
        raise HTTPException(404, "گروه خطا یافت نشد")
    group = result["group"]
    log_action(db, user.id, "RESOLVE_ERROR" if payload.resolved else "REOPEN_ERROR", "ErrorGroup", group.id,
               result["old"], result["new"])
    db.commit()
    db.refresh(group)
    return error_group_dict(group)


@router.post("/errors/client")
def report_client_error(data: ClientErrorIn, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    ref = record_error(
        data.source, data.message, data.detail, data.path, user.username,
        user_id=user.id,
        system_info=data.system_info or (request.headers.get("user-agent") or "نامشخص")[:300],
        device_id=data.device_id or request.headers.get("X-Device-ID") or current_device_id.get(),
        app_version=data.app_version or request.headers.get("X-App-Version"),
        user_agent=data.user_agent or request.headers.get("user-agent"),
        sync_info=data.sync_info, context=data.context,
        system_id=getattr(request.state, "system_id", DEFAULT_SYSTEM_ID),
        db=db,
    )
    return {"ref": ref}


@router.get("/users")
def list_users(db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    single_user.forbid_in_single_user()
    return [user_dict(u) for u in db.scalars(select(User).order_by(User.created_at.desc())).all()]


@router.post("/users", status_code=201)
def create_user(data: UserCreate, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    single_user.forbid_in_single_user()
    if data.role not in tenancy.SYSTEM_ROLES:
        raise HTTPException(422, "نقش کاربر نامعتبر است")
    system_id = getattr(request.state, "system_id", DEFAULT_SYSTEM_ID)
    if db.scalar(select(User).where(func.lower(User.username) == data.username)):
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است")
    if tenancy.username_used_by_other_system(data.username, system_id):
        raise HTTPException(409, "این نام کاربری در سیستم دیگری ثبت شده است؛ هر کاربر فقط به یک سیستم تعلق دارد")
    password_hash = hash_password(data.password)
    allowed_modules = encode_modules(data.allowed_modules)
    # The unique index on user_code guards the next-code read; retry a few times under concurrent requests.
    for attempt in range(USER_CODE_ATTEMPTS):
        obj = User(id=str(uuid4()), username=data.username, password_hash=password_hash,
                   full_name=data.full_name, mobile=data.mobile, role=data.role, is_active=True,
                   user_code=next_user_code(db), allowed_modules=allowed_modules)
        try:
            if system_id == DEFAULT_SYSTEM_ID:
                # The main database holds both users and memberships, so one transaction is atomic.
                db.add(obj)
                tenancy.upsert_membership(db, system_id, obj, active=obj.is_active)
                log_action(db, user.id, "CREATE", "User", obj.id, new_value=user_dict(obj))
                db.commit()
            else:
                # Tenant databases are separate from the control database. Reserve the username in the
                # control database first; the database unique index picks the winner in a race.
                with tenancy.claimed_membership(system_id, obj):
                    db.add(obj)
                    db.flush()
                    log_action(db, user.id, "CREATE", "User", obj.id, new_value=user_dict(obj))
                    db.commit()
            db.refresh(obj)
            return user_dict(obj)
        except HTTPException:
            db.rollback()
            raise
        except IntegrityError as exc:
            db.rollback()
            if (db.scalar(select(User.id).where(func.lower(User.username) == data.username))
                    or tenancy.username_used_by_other_system(data.username, system_id)):
                raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است") from exc
            if attempt == USER_CODE_ATTEMPTS - 1:
                raise HTTPException(409, USER_CODE_CONFLICT) from exc
            # Another request took this user code; re-read the highest code and retry.
        except Exception:
            db.rollback()
            raise


@router.patch("/users/{user_id}")
def update_user(user_id: str, data: UserUpdate, request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    single_user.forbid_in_single_user()
    obj = db.get(User, user_id)
    if not obj: raise HTTPException(404, "کاربر یافت نشد")
    old = user_dict(obj)
    values = data.model_dump(exclude_unset=True)
    password = values.pop("password", None)
    system_id = getattr(request.state, "system_id", DEFAULT_SYSTEM_ID)
    if "allowed_modules" in values:
        values["allowed_modules"] = encode_modules(values["allowed_modules"])
    if "role" in values and values["role"] not in tenancy.SYSTEM_ROLES:
        raise HTTPException(422, "نقش نامعتبر است")
    if values.get("is_active") is True and not obj.is_active and tenancy.username_used_by_other_system(obj.username, system_id):
        raise HTTPException(409, "این نام کاربری در سیستم دیگری ثبت شده است؛ هر کاربر فقط به یک سیستم تعلق دارد")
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
    tenancy.sync_membership(system_id, obj, active=obj.is_active)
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
    ensure_sent_party_editable(db, user, TruckCase.driver_id, obj.id, "راننده")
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
    ensure_sent_party_editable(db, user, TruckCase.cargo_owner_id, obj.id, "صاحب بار")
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
               page: int | None = Query(default=None, ge=1), page_size: int | None = Query(default=None, ge=1, le=200),
               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    paged, resolved_page, resolved_size, resolved_offset = page_window(page, page_size, limit, offset)
    stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner),
                                     joinedload(TruckCase.expenses), joinedload(TruckCase.attachments))
    filters = []
    if user.role == "RECORDER": filters.append(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": filters.append(or_(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]), TruckCase.created_by == user.id))
    if q:
        stmt = stmt.outerjoin(Driver, TruckCase.driver_id == Driver.id).outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
        filters.append(or_(TruckCase.case_number.ilike(f"%{q}%"), TruckCase.tractor_plate.ilike(f"%{q}%"),
                           TruckCase.declaration_number.ilike(f"%{q}%"), Driver.full_name.ilike(f"%{q}%"), CargoOwner.name.ilike(f"%{q}%")))
    if status_filter: filters.append(TruckCase.status == status_filter)
    if from_date: filters.append(TruckCase.entry_at >= sql_bound(db, from_date))
    if to_date: filters.append(TruckCase.entry_at <= sql_bound(db, to_date))
    if filters: stmt = stmt.where(*filters)
    stmt = stmt.order_by(TruckCase.entry_at.desc()).offset(resolved_offset).limit(resolved_size)
    items = [case_dict(c) for c in db.scalars(stmt).unique().all()]
    if not paged:
        return items
    count_stmt = select(func.count(TruckCase.id)).select_from(TruckCase)
    if q:
        count_stmt = count_stmt.outerjoin(Driver, TruckCase.driver_id == Driver.id).outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
    if filters: count_stmt = count_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0
    return page_result(items, total, resolved_page, resolved_size)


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
    ensure_sent_case_editable(user, obj)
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
    db.execute(delete(BankReconciliation).where(BankReconciliation.expense_id == obj.id))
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
                    page: int | None = Query(default=None, ge=1), page_size: int | None = Query(default=None, ge=1, le=200),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    paged, resolved_page, resolved_size, resolved_offset = page_window(page, page_size, limit, 0)
    filters = [BankLine.is_deleted.is_(False)]
    if bank_account:
        filters.append(BankLine.bank_account == bank_account)
    stmt = (select(BankLine).where(*filters).order_by(BankLine.occurred_at.desc())
            .offset(resolved_offset).limit(resolved_size))
    items = [bank_line_dict(x) for x in db.scalars(stmt).all()]
    if not paged:
        return items
    total = db.scalar(select(func.count(BankLine.id)).select_from(BankLine).where(*filters)) or 0
    return page_result(items, total, resolved_page, resolved_size)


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
    _block_trailer_payment_edit(user, obj)
    if data.version != obj.version: raise HTTPException(409, detail={"message": "تعارض نسخه ردیف", "server_version": obj.version})
    changes = data.model_dump(exclude_unset=True, exclude={"version"})
    if "bank_account" in changes:
        require_bank_account(db, changes["bank_account"])
    old = bank_line_dict(obj)
    for key, value in changes.items(): setattr(obj, key, value)
    if obj.debit_rial <= 0 and obj.credit_rial <= 0:
        raise HTTPException(422, "مبلغ برداشت یا واریز را وارد کنید")
    if obj.debit_rial <= 0 or {"debit_rial", "credit_rial", "bank_account", "occurred_at"} & changes.keys():
        db.execute(delete(BankReconciliation).where(BankReconciliation.bank_line_id == obj.id))
    obj.version += 1
    log_action(db, user.id, "UPDATE", "BankLine", obj.id, old, changes)
    db.commit(); db.refresh(obj); return bank_line_dict(obj)


@router.delete("/bank-lines/{line_id}")
def delete_bank_line(line_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    obj = db.get(BankLine, line_id)
    if not obj or obj.is_deleted: raise HTTPException(404, "ردیف صورتحساب یافت نشد")
    _block_trailer_payment_edit(user, obj)
    old = bank_line_dict(obj)
    obj.is_deleted = True; obj.version += 1
    db.execute(delete(BankReconciliation).where(BankReconciliation.bank_line_id == obj.id))
    log_action(db, user.id, "DELETE", "BankLine", obj.id, old, {"is_deleted": True})
    db.commit()
    return {"id": obj.id, "deleted": True, "audit_logged": True}


def _existing_line_fingerprints(db: Session, account: str) -> Counter:
    rows = db.scalars(select(BankLine).where(BankLine.bank_account == account, BankLine.is_deleted.is_(False))).all()
    return Counter(row_fingerprint(line.occurred_at, line.debit_rial, line.credit_rial, line.reference, line.description)
                   for line in rows)


@router.post("/bank-lines/import/preview")
async def preview_bank_import(file: UploadFile = File(...), bank_account: str = Form(...),
                              db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    """Read an Excel/CSV/PDF bank statement and mark usable, duplicate and invalid rows before saving."""
    account = bank_account.strip()
    require_bank_account(db, account)
    file_name = sanitize_filename(file.filename, "statement")
    extension = Path(file_name).suffix.lower()
    if extension not in SUPPORTED_BANK_IMPORT_FORMATS:
        raise HTTPException(415, "فقط فایل‌های Excel (xlsx)، CSV و PDF متنی مجاز است")
    content = await read_upload_limited(file)
    try:
        file_format, parsed = parse_statement(content, file_name)
    except BankFileTypeError as exc:
        raise HTTPException(415, str(exc))
    except BankImportError as exc:
        raise HTTPException(422, str(exc))
    existing = _existing_line_fingerprints(db, account)
    rows = []
    for item in parsed:
        occurred_at = item["occurred_at"]
        row = {"row": item["row"], "occurred_at": occurred_at.isoformat() if occurred_at else None,
               "occurred_at_jalali": stored_jalali_date(occurred_at) if occurred_at else None,
               "time": stored_local_time(occurred_at) if occurred_at else None,
               "title": item["title"], "description": item["description"], "reference": item["reference"],
               "debit_rial": item["debit_rial"], "credit_rial": item["credit_rial"], "error": item["error"],
               "duplicate": False, "valid": False}
        if item["error"] is None:
            key = row_fingerprint(occurred_at, item["debit_rial"], item["credit_rial"],
                                  item["reference"], item["description"])
            if existing[key] > 0:
                existing[key] -= 1
                row["duplicate"] = True
            else:
                row["valid"] = True
        rows.append(row)
    return {"file_name": file_name[:255], "format": file_format, "bank_account": account, "rows": rows,
            "total_count": len(rows), "valid_count": sum(1 for row in rows if row["valid"]),
            "duplicate_count": sum(1 for row in rows if row["duplicate"]),
            "error_count": sum(1 for row in rows if row["error"])}


@router.post("/bank-lines/import")
def import_bank_lines(data: BankLineImportCommit, db: Session = Depends(get_db),
                      user: User = Depends(require_roles(*BANK_ROLES))):
    """Save selected rows of a previewed statement; rows already saved for the account are skipped."""
    account = data.bank_account.strip()
    require_bank_account(db, account)
    if any(row.debit_rial <= 0 and row.credit_rial <= 0 for row in data.rows):
        raise HTTPException(422, "مبلغ برداشت یا واریز را وارد کنید")
    existing = _existing_line_fingerprints(db, account)
    imported = duplicates = 0
    for row in data.rows:
        key = row_fingerprint(row.occurred_at, row.debit_rial, row.credit_rial, row.reference, row.description)
        if existing[key] > 0:
            existing[key] -= 1
            duplicates += 1
            continue
        db.add(BankLine(id=str(uuid4()), bank_account=account, occurred_at=row.occurred_at,
                        description=row.description, reference=row.reference, title=row.title,
                        reason=row.reason, debit_rial=row.debit_rial, credit_rial=row.credit_rial,
                        created_by=user.id, version=1))
        imported += 1
    if imported:
        log_action(db, user.id, "IMPORT", "BankLine", account,
                   new_value={"bank_account": account, "imported_count": imported,
                              "duplicate_count": duplicates, "file_name": data.file_name})
        db.commit()
    return {"bank_account": account, "imported_count": imported, "duplicate_count": duplicates}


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
    raw_name = file.filename or ""
    ext = Path(sanitize_filename(raw_name, "document")).suffix.lower()
    allowed = ALLOWED_ATTACHMENT_TYPES
    if ext not in allowed: raise HTTPException(415, "فقط JPG، JPEG، PNG و PDF مجاز است")
    content = await read_upload_limited(file)
    validate_attachment_content(ext, content)
    checksum = hashlib.sha256(content).hexdigest()
    # The same receipt may back several expenses of one case: a row is unique per
    # (case, expense, checksum). Re-uploading to the same target is an idempotent replay.
    duplicate = find_attachment(db, case_id, expense_id, checksum)
    if duplicate:
        return JSONResponse(status_code=200, content=attachment_response(duplicate, duplicate=True))
    # Stored names carry the Jalali upload date-time, the same pattern as backup files.
    stored_name = f"{file_stamp()}_{uuid4().hex[:12]}{ext}"
    try:
        folder = safe_join(tenant_upload_dir(db), case.case_number)
        stored_path = safe_join(folder, stored_name)
    except ValueError as exc:
        raise HTTPException(400, "مسیر ذخیره‌سازی سند نامعتبر است") from exc
    folder.mkdir(parents=True, exist_ok=True)
    stored_path.write_bytes(content)
    obj = Attachment(id=str(uuid4()), truck_case_id=case_id, expense_id=expense_id,
                     original_name=sanitize_filename(raw_name, f"document{ext}"), stored_name=stored_name,
                     content_type=allowed[ext], size_bytes=len(content), checksum=checksum, uploaded_by=user.id, sync_status="SYNCED")
    try:
        with db.begin_nested():
            db.add(obj); db.flush()
    except IntegrityError:
        stored_path.unlink(missing_ok=True)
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


def attachment_file_path(db: Session, case: TruckCase, stored_name: str) -> Path | None:
    """Resolve a stored attachment inside the tenant upload folder, or None for unsafe paths."""
    try:
        return safe_join(tenant_upload_dir(db), case.case_number, stored_name)
    except ValueError:
        return None


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    obj = db.get(Attachment, attachment_id)
    if not obj: raise HTTPException(404, "سند یافت نشد")
    case = get_case(db, obj.truck_case_id); require_case_access(user, case)
    path = attachment_file_path(db, case, obj.stored_name)
    if not path or not path.is_file(): raise HTTPException(404, "فایل سند روی سرور موجود نیست")
    suffix = Path(obj.stored_name or "").suffix.lower() or ".dat"
    filename = sanitize_filename(obj.original_name, f"document{suffix}")
    return FileResponse(path, media_type=obj.content_type, filename=filename,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


def _sync_utc_bound(db: Session, since: datetime) -> datetime:
    """Comparison bound for created_at/updated_at columns (stored as UTC, naive on SQLite)."""
    if db.get_bind().dialect.name == "sqlite":
        value = since.astimezone(timezone.utc) if since.tzinfo is not None else since.replace(tzinfo=timezone.utc)
        return value.replace(tzinfo=None)
    return since if since.tzinfo is not None else since.replace(tzinfo=timezone.utc)


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Weak comparison for If-None-Match (HTTP allows weak tags for GET revalidation)."""
    if not if_none_match:
        return False

    def normalize(value: str) -> str:
        value = value.strip()
        return value[2:].strip() if value.startswith("W/") else value

    target = normalize(etag)
    return any(candidate.strip() == "*" or normalize(candidate) == target
               for candidate in if_none_match.split(","))


@router.get("/sync/bootstrap")
def sync_bootstrap(request: Request, since: datetime | None = Query(default=None),
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Initial or incremental sync payload with gzip, ETag/304 and deletion tombstones.

    Devices first call without ``since``, store ``server_time`` as the cursor, then call
    ``?since=<cursor>`` to receive only rows changed after that cursor. Approved case
    deletions and soft-deleted expenses/receipts/categories are listed by id so local
    caches can remove them. A weak ETag over the payload (without the moving server_time)
    lets unchanged requests return 304 Not Modified.
    """
    now = utcnow()
    bound = _sync_utc_bound(db, since) if since is not None else None
    case_stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner),
                                          joinedload(TruckCase.expenses), joinedload(TruckCase.attachments))
    if user.role == "RECORDER":
        case_stmt = case_stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING":
        # An accountant only receives the trailers that were sent to their own inbox.
        mine = select(ExportBatchItem.truck_case_id).join(ExportBatch, ExportBatch.id == ExportBatchItem.export_batch_id).where(ExportBatch.recipient_id == user.id)
        case_stmt = case_stmt.where(TruckCase.id.in_(mine))
    deleted_expense_ids: list[str] = []
    deleted_receipt_ids: list[str] = []
    deleted_category_ids: list[str] = []
    if bound is not None:
        # Incremental sync: only rows whose business data changed at or after the cursor.
        changed_ids: set[str] = set(db.scalars(select(TruckCase.id).where(TruckCase.updated_at >= bound)).all())
        changed_ids.update(db.scalars(select(Expense.truck_case_id).where(Expense.updated_at >= bound)).all())
        changed_ids.update(db.scalars(select(Receipt.truck_case_id).where(Receipt.updated_at >= bound)).all())
        changed_ids.update(db.scalars(select(Attachment.truck_case_id).where(Attachment.uploaded_at >= bound)).all())
        # A new or decided deletion request changes the case's deletion_pending flag.
        changed_ids.update(db.scalars(select(CaseDeletionRequest.truck_case_id).where(or_(
            CaseDeletionRequest.created_at >= bound, CaseDeletionRequest.decided_at >= bound))).all())
        deleted_expense_ids = list(db.scalars(select(Expense.id).where(Expense.is_deleted.is_(True),
                                                                    Expense.updated_at >= bound)
                                               .order_by(Expense.id)).all())
        deleted_receipt_ids = list(db.scalars(select(Receipt.id).where(Receipt.is_deleted.is_(True),
                                                                      Receipt.updated_at >= bound)
                                               .order_by(Receipt.id)).all())
        deleted_category_ids = list(db.scalars(select(ExpenseCategory.id).where(ExpenseCategory.is_active.is_(False),
                                                                              ExpenseCategory.updated_at >= bound)
                                                 .order_by(ExpenseCategory.id)).all())
        case_rows = (db.scalars(case_stmt.where(TruckCase.id.in_(changed_ids))
                                .order_by(TruckCase.entry_at.desc(), TruckCase.id.desc())).unique().all()
                     if changed_ids else [])
        driver_rows = db.scalars(select(Driver).where(Driver.updated_at >= bound)
                                 .order_by(Driver.full_name, Driver.id)).all()
        owner_rows = db.scalars(select(CargoOwner).where(CargoOwner.updated_at >= bound)
                                .order_by(CargoOwner.name, CargoOwner.id)).all()
        category_rows = db.scalars(select(ExpenseCategory).where(ExpenseCategory.is_active.is_(True),
                                                                ExpenseCategory.updated_at >= bound)
                                   .order_by(ExpenseCategory.sort_order, ExpenseCategory.id)).all()
    else:
        if settings.single_user_mode:
            # One database, one user, no device copy to keep in step: every unfinished trailer is always listed
            # and the most recent finished ones fill the rest, instead of cutting the whole list at 500.
            open_rows = db.scalars(case_stmt.where(TruckCase.status.in_(single_user.UNFINISHED_STATUSES))
                                   .order_by(TruckCase.entry_at.desc(), TruckCase.id.desc())).unique().all()
            done_rows = db.scalars(case_stmt.where(TruckCase.status.notin_(single_user.UNFINISHED_STATUSES))
                                   .order_by(TruckCase.entry_at.desc(), TruckCase.id.desc())
                                   .limit(single_user.FINISHED_CASES_IN_LIST)).unique().all()
            case_rows = sorted([*open_rows, *done_rows], key=lambda c: (c.entry_at, c.id), reverse=True)
        else:
            case_rows = db.scalars(case_stmt.order_by(TruckCase.entry_at.desc(), TruckCase.id.desc())
                                   .limit(500)).unique().all()
        driver_rows = db.scalars(select(Driver).order_by(Driver.full_name, Driver.id)).all()
        owner_rows = db.scalars(select(CargoOwner).order_by(CargoOwner.name, CargoOwner.id)).all()
        category_rows = db.scalars(select(ExpenseCategory).where(ExpenseCategory.is_active.is_(True))
                                   .order_by(ExpenseCategory.sort_order, ExpenseCategory.id)).all()
    case_ids = [c.id for c in case_rows]
    if case_ids:
        expense_stmt = select(Expense).where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))
        attachment_stmt = select(Attachment).where(Attachment.truck_case_id.in_(case_ids))
        if bound is not None:
            # Unchanged expenses/documents stay on the device; send only the changed rows.
            expense_stmt = expense_stmt.where(Expense.updated_at >= bound)
            attachment_stmt = attachment_stmt.where(Attachment.uploaded_at >= bound)
        active_expenses = db.scalars(expense_stmt.order_by(Expense.occurred_at, Expense.id)).all()
        receipt_totals = dict(db.execute(select(Receipt.truck_case_id, func.sum(Receipt.amount_rial))
                                         .where(Receipt.truck_case_id.in_(case_ids), Receipt.is_deleted.is_(False))
                                         .group_by(Receipt.truck_case_id)).all())
        attachment_rows = db.scalars(attachment_stmt.order_by(Attachment.uploaded_at, Attachment.id)).all()
        pending_delete_ids = set(db.scalars(select(CaseDeletionRequest.truck_case_id)
                                            .where(CaseDeletionRequest.status == "PENDING",
                                                   CaseDeletionRequest.truck_case_id.in_(case_ids))).all())
    else:
        active_expenses = []
        receipt_totals = {}
        attachment_rows = []
        pending_delete_ids = set()
    case_items = []
    for c in case_rows:
        item = case_dict(c)
        receipts_total = int(receipt_totals.get(c.id, 0) or 0)
        item["total_receipts_rial"] = receipts_total
        item["balance_rial"] = item["total_expenses_rial"] - receipts_total
        item["sent_to_pc"] = bool(c.sent_to_pc)
        item["deletion_pending"] = c.id in pending_delete_ids
        case_items.append(item)
    deleted_cases_stmt = select(CaseDeletionRequest.truck_case_id).where(
        CaseDeletionRequest.status == "APPROVED")
    if bound is not None:
        deleted_cases_stmt = deleted_cases_stmt.where(or_(
            CaseDeletionRequest.decided_at >= bound,
            and_(CaseDeletionRequest.decided_at.is_(None), CaseDeletionRequest.created_at >= bound)))
    deleted_case_ids = list(db.scalars(deleted_cases_stmt.distinct()
                                       .order_by(CaseDeletionRequest.truck_case_id)).all())
    payload = {
        "cases": case_items,
        # Trailers removed after an approved deletion request, so devices drop their cached copy.
        "deleted_case_ids": deleted_case_ids,
        "deleted_expense_ids": deleted_expense_ids,
        "deleted_receipt_ids": deleted_receipt_ids,
        "deleted_category_ids": deleted_category_ids,
        "drivers": [driver_dict(x) for x in driver_rows],
        "owners": [owner_dict(x) for x in owner_rows],
        "categories": [category_dict(x) for x in category_rows],
        "expenses": [expense_dict(x) for x in active_expenses],
        "attachments": [{"id": a.id, "truck_case_id": a.truck_case_id, "expense_id": a.expense_id,
                         "original_name": a.original_name, "content_type": a.content_type,
                         "size_bytes": a.size_bytes, "checksum": a.checksum, "uploaded_at": a.uploaded_at,
                         "sync_status": a.sync_status} for a in attachment_rows],
        "incremental": bound is not None,
        "server_time": now.isoformat(),
    }
    encoded = jsonable_encoder(payload)
    etag_source = {key: value for key, value in encoded.items() if key != "server_time"}
    digest = hashlib.sha256(json.dumps(etag_source, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()[:32]
    etag = f'W/"{digest}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Vary": "Authorization, X-System"}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    body = json.dumps(encoded, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # Compact counters are computed in SQL instead of loading all cases into Python.
    conditions = []
    if user.role == "RECORDER": conditions.append(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": conditions.append(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    today = datetime.now(app_tz()).date()
    start = _day_start(db, today)
    end = _day_start(db, today + timedelta(days=1))
    today_cases = db.scalar(select(func.count(TruckCase.id)).where(*conditions, TruckCase.entry_at >= start,
                                                                TruckCase.entry_at < end)) or 0
    status_counts = dict(db.execute(select(TruckCase.status, func.count(TruckCase.id)).where(*conditions)
                                    .group_by(TruckCase.status)).all())
    return {"today_cases": int(today_cases),
            "in_progress": sum(count for status, count in status_counts.items() if status in {"OPEN", "IN_PROGRESS"}),
            "ready_for_accounting": int(status_counts.get("READY_FOR_ACCOUNTING", 0) or 0),
            "exported": sum(count for status, count in status_counts.items() if status in {"EXPORTED", "CLOSED"}),
            "pending_sync": None, "sync_note": "وضعیت صف همگام‌سازی فقط در هر دستگاه محلی محاسبه می‌شود."}


def _search_filters_dep(
    q: str = Query(default="", max_length=200),
    scope: str = Query(default="all", max_length=30),
    case_number: str = Query(default="", max_length=80),
    plate: str = Query(default="", max_length=60),
    owner: str = Query(default="", max_length=160),
    account: str = Query(default="", max_length=120),
    date_from: str | None = Query(default=None, max_length=20),
    date_to: str | None = Query(default=None, max_length=20),
    amount_min: int | None = Query(default=None, ge=0),
    amount_max: int | None = Query(default=None, ge=0),
) -> SearchFiltersIn:
    try:
        return SearchFiltersIn(q=q, scope=scope, case_number=case_number, plate=plate, owner=owner,
                               account=account, date_from=date_from, date_to=date_to,
                               amount_min=amount_min, amount_max=amount_max)
    except ValidationError as exc:
        message = exc.errors()[0].get("msg", "فیلتر جست‌وجو معتبر نیست")
        raise HTTPException(422, message.removeprefix("Value error, ")) from exc


@router.get("/search")
def search_all(filters: SearchFiltersIn = Depends(_search_filters_dep), db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    try:
        return run_global_search(db, user, filters.model_dump())
    except SearchValidationError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/search/saved-filters")
def list_saved_search_filters(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(SavedSearchFilter).where(SavedSearchFilter.user_id == user.id)
                      .order_by(SavedSearchFilter.name)).all()
    return [saved_filter_dict(row) for row in rows]


@router.post("/search/saved-filters")
def save_search_filter(data: SavedSearchFilterIn, db: Session = Depends(get_db),
                       user: User = Depends(get_current_user)):
    row = save_saved_filter(db, user, data.name, data.filters.model_dump())
    return saved_filter_dict(row)


@router.delete("/search/saved-filters/{filter_id}")
def delete_search_filter(filter_id: str, db: Session = Depends(get_db),
                        user: User = Depends(get_current_user)):
    if not delete_saved_filter(db, user, filter_id):
        raise HTTPException(404, "فیلتر ذخیره‌شده یافت نشد")
    return {"deleted": True, "id": filter_id}


def _expense_summary_report(db: Session, user: User, from_date: datetime | None, to_date: datetime | None,
                            group_by: str) -> list[dict]:
    validate_report_range(from_date, to_date)
    filters = [Expense.is_deleted.is_(False), *_case_scope_conditions(user)]
    if from_date: filters.append(Expense.occurred_at >= sql_bound(db, from_date))
    if to_date: filters.append(Expense.occurred_at <= sql_bound(db, to_date))
    count_stmt = (select(func.count(Expense.id)).select_from(Expense)
                  .join(TruckCase, Expense.truck_case_id == TruckCase.id).where(*filters))
    enforce_report_limit(int(db.scalar(count_stmt) or 0), "هزینه")

    stmt = select(Expense.amount_rial).select_from(Expense).join(TruckCase, Expense.truck_case_id == TruckCase.id)
    if group_by == "category":
        key_expr = Expense.category_name_snapshot
    elif group_by == "type":
        key_expr = Expense.expense_type_snapshot
    elif group_by == "user":
        stmt = stmt.outerjoin(User, Expense.created_by == User.id)
        key_expr = func.coalesce(User.full_name, "کاربر حذف‌شده")
    else:
        stmt = stmt.outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
        key_expr = func.coalesce(CargoOwner.name, "بدون صاحب بار")
    stmt = (stmt.with_only_columns(key_expr.label("group_name"), func.coalesce(func.sum(Expense.amount_rial), 0).label("amount_rial"))
            .where(*filters).group_by(key_expr))
    grouped = {key: int(amount or 0) for key, amount in db.execute(stmt).all()}
    return [{"group": key, "amount_rial": amount} for key, amount in sorted(grouped.items())]


_EXPENSE_SUMMARY_GROUP_LABELS = {"category": "نوع هزینه", "owner": "صاحب بار", "type": "ثابت / متغیر",
                                 "user": "کاربر ثبت‌کننده"}


@router.get("/reports/expense-summary")
def expense_summary(from_date: datetime | None = None, to_date: datetime | None = None,
                    group_by: str = Query(default="category", pattern="^(category|owner|type|user)$"),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    params = {"from_date": from_date.isoformat() if from_date else None,
              "to_date": to_date.isoformat() if to_date else None, "group_by": group_by}
    return cached_summary(db, "expense-summary", user, params,
                          lambda: _expense_summary_report(db, user, from_date, to_date, group_by))


@router.get("/reports/expense-summary/export.pdf")
def export_expense_summary_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                               group_by: str = Query(default="category", pattern="^(category|owner|type|user)$"),
                               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = _expense_summary_report(db, user, from_date, to_date, group_by)
    group_label = _EXPENSE_SUMMARY_GROUP_LABELS[group_by]
    range_label = _report_range_label(from_date, to_date)
    return _report_pdf(db, "expense-summary",
                       lambda: build_expense_summary_pdf(rows, group_label, range_label, _report_prepared_at()))


def _owner_profit_report(db: Session, user: User, from_date: datetime | None, to_date: datetime | None) -> list[dict]:
    """Profit per cargo owner: SQL totals and group by owner name."""
    validate_report_range(from_date, to_date)
    case_filters = _case_scope_conditions(user)
    if from_date: case_filters.append(TruckCase.entry_at >= sql_bound(db, from_date))
    if to_date: case_filters.append(TruckCase.entry_at <= sql_bound(db, to_date))
    enforce_report_limit(int(db.scalar(select(func.count(TruckCase.id)).where(*case_filters)) or 0), "پرونده")
    scope = (select(TruckCase.id.label("case_id"), CargoOwner.name.label("owner_name"))
             .select_from(TruckCase).outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
             .where(*case_filters).subquery())
    expense_totals = (select(Expense.truck_case_id.label("case_id"), func.sum(Expense.amount_rial).label("amount_rial"))
                      .where(Expense.is_deleted.is_(False)).group_by(Expense.truck_case_id).subquery())
    receipt_totals = (select(Receipt.truck_case_id.label("case_id"), func.sum(Receipt.amount_rial).label("amount_rial"))
                      .where(Receipt.is_deleted.is_(False)).group_by(Receipt.truck_case_id).subquery())
    owner_expr = func.coalesce(scope.c.owner_name, "بدون صاحب بار")
    stmt = (select(owner_expr.label("owner"), func.count(scope.c.case_id).label("case_count"),
                   func.coalesce(func.sum(expense_totals.c.amount_rial), 0).label("expenses_rial"),
                   func.coalesce(func.sum(receipt_totals.c.amount_rial), 0).label("receipts_rial"))
            .select_from(scope)
            .outerjoin(expense_totals, scope.c.case_id == expense_totals.c.case_id)
            .outerjoin(receipt_totals, scope.c.case_id == receipt_totals.c.case_id)
            .group_by(owner_expr))
    result = []
    for owner, case_count, expenses, receipts in db.execute(stmt).all():
        item = {"owner": owner, "case_count": int(case_count or 0),
                "expenses_rial": int(expenses or 0), "receipts_rial": int(receipts or 0)}
        item["profit_rial"] = item["receipts_rial"] - item["expenses_rial"]
        result.append(item)
    return sorted(result, key=lambda x: x["profit_rial"], reverse=True)


@router.get("/reports/owner-profit")
def owner_profit(from_date: datetime | None = None, to_date: datetime | None = None,
                 db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Profit per cargo owner: total receipts minus total expenses of the owner's cases."""
    params = {"from_date": from_date.isoformat() if from_date else None,
              "to_date": to_date.isoformat() if to_date else None}
    return cached_summary(db, "owner-profit", user, params,
                          lambda: _owner_profit_report(db, user, from_date, to_date))


@router.get("/reports/owner-profit/export.pdf")
def export_owner_profit_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = _owner_profit_report(db, user, from_date, to_date)
    range_label = _report_range_label(from_date, to_date)
    return _report_pdf(db, "owner-profit",
                       lambda: build_owner_profit_pdf(rows, range_label, _report_prepared_at()))


def _incomplete_documents_report(db: Session, user: User) -> list[dict]:
    stmt = select(TruckCase).options(joinedload(TruckCase.expenses)).where(TruckCase.status.in_(["OPEN", "IN_PROGRESS", "READY_FOR_ACCOUNTING"]))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status == "READY_FOR_ACCOUNTING")
    limit = report_max_rows()
    if limit:
        stmt = stmt.limit(limit + 1)
    cases = db.scalars(stmt).unique().all()
    enforce_report_limit(len(cases), "پرونده")
    result = []
    for c in cases:
        for e in c.expenses:
            if e.is_deleted: continue
            if e.requires_attachment_snapshot:
                count = db.scalar(select(func.count()).select_from(Attachment).where(Attachment.expense_id == e.id)) or 0
                if count == 0:
                    result.append({"case_number": c.case_number, "expense_id": e.id, "category": e.category_name_snapshot, "amount_rial": e.amount_rial})
                    enforce_report_limit(len(result), "سند ناقص")
    return result


@router.get("/reports/incomplete-documents")
def incomplete_documents(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _incomplete_documents_report(db, user)


@router.get("/reports/incomplete-documents/export.pdf")
def export_incomplete_documents_pdf(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = _incomplete_documents_report(db, user)
    return _report_pdf(db, "incomplete-documents",
                       lambda: build_incomplete_documents_pdf(rows, _report_prepared_at()))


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


def _case_scope_conditions(user: User) -> list:
    """TruckCase filter shared by report queries for the user's role."""
    conditions = []
    if user.role == "RECORDER":
        conditions.append(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING":
        conditions.append(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    return conditions


def _report_cases(db: Session, user: User, from_date: datetime | None, to_date: datetime | None, case_ids: list[str]):
    """Cases visible to this role in the date range; the recorder sees only their own cases."""
    validate_report_range(from_date, to_date)
    stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner))
    if user.role == "RECORDER": stmt = stmt.where(TruckCase.created_by == user.id)
    if user.role == "ACCOUNTING": stmt = stmt.where(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]))
    if from_date: stmt = stmt.where(TruckCase.entry_at >= sql_bound(db, from_date))
    if to_date: stmt = stmt.where(TruckCase.entry_at <= sql_bound(db, to_date))
    if case_ids: stmt = stmt.where(TruckCase.id.in_(case_ids))
    limit = report_max_rows()
    if limit:
        stmt = stmt.limit(limit + 1)
    cases = db.scalars(stmt.order_by(TruckCase.entry_at.desc())).unique().all()
    enforce_report_limit(len(cases), "پرونده")
    return cases


def _case_expenses(db: Session, case_ids: list[str]) -> dict[str, list[Expense]]:
    grouped: dict[str, list[Expense]] = {case_id: [] for case_id in case_ids}
    if not case_ids:
        return grouped
    stmt = select(Expense).where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))
    limit = report_max_rows()
    if limit:
        stmt = stmt.limit(limit + 1)
    rows = db.scalars(stmt.order_by(Expense.occurred_at.asc())).all()
    enforce_report_limit(len(rows), "هزینه")
    for expense in rows:
        grouped.setdefault(expense.truck_case_id, []).append(expense)
    return grouped


def _report_case_item(case: TruckCase, expenses: list[Expense]) -> dict:
    items = [{"id": e.id, "category_name": e.category_name_snapshot or "", "expense_type": e.expense_type_snapshot,
              "amount_rial": e.amount_rial, "date_jalali": stored_jalali_date(e.occurred_at),
              "time": stored_local_time(e.occurred_at), "description": e.description or ""} for e in expenses]
    return {"id": case.id, "case_number": case.case_number, "tractor_plate": case.tractor_plate,
            "date_jalali": stored_jalali_date(case.entry_at), "time": stored_local_time(case.entry_at),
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
    start = stored_jalali_date(from_date) if from_date else None
    end = stored_jalali_date(to_date) if to_date else None
    if start and end: return f"از {start} تا {end}"
    if start: return f"از {start}"
    if end: return f"تا {end}"
    return "همه تاریخ‌ها"


XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _report_prepared_at() -> str:
    now = utcnow()
    return f"{jalali_date(now)} {local_time(now)}"


STREAM_CHUNK_SIZE = 64 * 1024


def _temp_report_path(suffix: str) -> Path:
    handle, name = tempfile.mkstemp(prefix="gomrok-report-", suffix=suffix)
    os.close(handle)
    return Path(name)


def _stream_file_response(path: Path, media_type: str, filename: str) -> StreamingResponse:
    """Stream a prepared report file in chunks and delete it after the response."""
    def chunks():
        try:
            with open(path, "rb") as handle:
                while chunk := handle.read(STREAM_CHUNK_SIZE):
                    yield chunk
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return StreamingResponse(chunks(), media_type=media_type,
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _bytes_file_response(data: bytes, media_type: str, filename: str, suffix: str = ".dat") -> StreamingResponse:
    """Write bytes to a temporary file and stream the response from disk."""
    path = _temp_report_path(suffix)
    try:
        with open(path, "wb") as handle:
            handle.write(data)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return _stream_file_response(path, media_type, filename)


def _pdf_response(pdf: bytes, filename: str) -> StreamingResponse:
    return _bytes_file_response(pdf, "application/pdf", filename, ".pdf")


def _report_pdf(db: Session, name: str, build) -> StreamingResponse:
    """Build one report PDF under the active system labels and return it with the Jalali-stamped file name."""
    with use_labels(db):
        pdf = build()
    return _pdf_response(pdf, f"Gomrok-{name}-{file_stamp()}.pdf")


def _localize_workbook(wb: Workbook, labels: dict[str, str]) -> Workbook:
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    cell.value = safe_excel_text(localize_text(cell.value, labels))
    return wb


class _StreamingSheet:
    """Write-only sheet: localizes, escapes and formats each row as it is appended."""
    format_on_write = True

    def __init__(self, workbook: "_StreamingWorkbook", sheet):
        self._workbook = workbook
        self._sheet = sheet
        self._header_done = False
        self._money_columns: set[int] = set()

    @property
    def title(self):
        return self._sheet.title

    @title.setter
    def title(self, value):
        self._sheet.title = value

    def append(self, row) -> None:
        values = list(row)
        labels = self._workbook.labels
        if not self._header_done:
            self._header_done = True
            headers = [str(value or "") for value in values]
            self._money_columns = {index for index, header in enumerate(headers, start=1)
                                   if any(hint in header.lower() for hint in AMOUNT_COLUMN_HINTS)}
            for index, header in enumerate(headers, start=1):
                self._sheet.column_dimensions[get_column_letter(index)].width = min(max(len(header) + 2, 14), 48)
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill("solid", fgColor="1E3A8A")
            cells = []
            for value in values:
                cell = WriteOnlyCell(self._sheet, value=safe_excel_text(localize_text(value, labels))
                                     if isinstance(value, str) else value)
                cell.font = header_font
                cell.fill = header_fill
                cells.append(cell)
            self._sheet.append(cells)
            return
        cells = []
        for index, value in enumerate(values, start=1):
            if isinstance(value, str):
                value = safe_excel_text(localize_text(value, labels))
            if index in self._money_columns and isinstance(value, (int, float)) and not isinstance(value, bool):
                cell = WriteOnlyCell(self._sheet, value=value)
                cell.number_format = "#,##0"
                cells.append(cell)
            else:
                cells.append(value)
        self._sheet.append(cells)


class _StreamingWorkbook:
    """Openpyxl write-only workbook. Rows go to disk through temp XML files instead of RAM."""
    streaming = True

    def __init__(self, labels: dict[str, str]):
        self.labels = labels
        self._workbook = Workbook(write_only=True)
        self._active = _StreamingSheet(self, self._workbook.create_sheet("Sheet"))

    @property
    def active(self) -> _StreamingSheet:
        return self._active

    def create_sheet(self, title: str | None = None) -> _StreamingSheet:
        return _StreamingSheet(self, self._workbook.create_sheet(title or "Sheet"))

    def save(self, filename: str) -> None:
        self._workbook.save(filename)


def _xlsx_response(wb: Workbook, filename: str, db: Session) -> StreamingResponse:
    if not getattr(wb, "streaming", False):
        _localize_workbook(wb, load_labels(db))
    path = _temp_report_path(".xlsx")
    try:
        wb.save(str(path))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return _stream_file_response(path, XLSX_MEDIA_TYPE, filename)


def _is_trailer_payment_line(line: BankLine) -> bool:
    """True for bank lines made by a trailer expense acknowledgement, old or new."""
    return bool(line.truck_case_id) or payment_case_number(line.title, line.description) is not None


def _block_trailer_payment_edit(user: User, line: BankLine) -> None:
    if user.role == "ACCOUNTING" and _is_trailer_payment_line(line):
        raise HTTPException(403, "تراکنش‌های ایجادشده از اعلام هزینه تریلی برای حسابدار قابل ویرایش یا حذف نیست")


def _bank_report(db: Session, from_date: datetime | None, to_date: datetime | None, bank_account: str | None,
                 user: User | None = None) -> dict:
    """Bank accounts summary and statement lines for a date range and optional account title."""
    validate_report_range(from_date, to_date)
    if user is None:
        return _bank_report_data(db, from_date, to_date, bank_account)
    params = {"from_date": from_date.isoformat() if from_date else None,
              "to_date": to_date.isoformat() if to_date else None, "bank_account": bank_account}
    return cached_summary(db, "bank-accounts", user, params,
                          lambda: _bank_report_data(db, from_date, to_date, bank_account))


def _bank_report_data(db: Session, from_date: datetime | None, to_date: datetime | None, bank_account: str | None) -> dict:
    all_accounts = db.scalars(select(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_title)).all()
    accounts = [b for b in all_accounts if not bank_account or b.account_title == bank_account]
    available = [{"id": b.id, "account_title": b.account_title, "bank_name": b.bank_name} for b in all_accounts]
    titles = [b.account_title for b in accounts]
    if not accounts:
        empty_totals = {key: 0 for key in ("opening_balance_rial", "period_credit_rial", "period_debit_rial",
                                           "closing_balance_rial", "balance_rial")}
        return {"available_accounts": available, "accounts": [], "lines": [], "expense_items": [], "totals": empty_totals}
    from_bound = sql_bound(db, from_date) if from_date else None
    to_bound = sql_bound(db, to_date) if to_date else None
    movement = func.coalesce(BankLine.credit_rial, 0) - func.coalesce(BankLine.debit_rial, 0)
    line_filters = [BankLine.is_deleted.is_(False), BankLine.bank_account.in_(titles)]
    period_conditions = []
    if from_bound is not None: period_conditions.append(BankLine.occurred_at >= from_bound)
    if to_bound is not None: period_conditions.append(BankLine.occurred_at <= to_bound)

    def period_sum(value):
        if period_conditions:
            return func.coalesce(func.sum(sql_case((and_(*period_conditions), value), else_=0)), 0)
        return func.coalesce(func.sum(value), 0)

    # Opening/credit/debit/closing sums come from one grouped SQL query, not per-line Python loops.
    before_expr = (func.coalesce(func.sum(sql_case((BankLine.occurred_at < from_bound, movement), else_=0)), 0)
                   if from_bound is not None else literal(0))
    through_expr = (func.coalesce(func.sum(sql_case((BankLine.occurred_at <= to_bound, movement), else_=0)), 0)
                    if to_bound is not None else func.coalesce(func.sum(movement), 0))
    summary_stmt = (select(BankLine.bank_account.label("bank_account"), before_expr.label("before_from"),
                           period_sum(func.coalesce(BankLine.credit_rial, 0)).label("period_credit"),
                           period_sum(func.coalesce(BankLine.debit_rial, 0)).label("period_debit"),
                           through_expr.label("through_to"),
                           func.coalesce(func.sum(movement), 0).label("all_movement"))
                    .where(*line_filters).group_by(BankLine.bank_account))
    summaries = {row.bank_account: row for row in db.execute(summary_stmt).all()}

    count_stmt = select(func.count(BankLine.id)).where(*line_filters, *period_conditions)
    enforce_report_limit(int(db.scalar(count_stmt) or 0), "تراکنش بانکی")
    limit = report_max_rows()
    running_expr = func.sum(movement).over(
        partition_by=BankLine.bank_account,
        order_by=(BankLine.occurred_at, BankLine.created_at, BankLine.id), rows=(None, 0)).label("running_movement")
    line_stmt = (select(BankLine.id, BankLine.bank_account, BankLine.occurred_at, BankLine.description,
                        BankLine.reference, BankLine.debit_rial, BankLine.credit_rial, BankLine.title,
                        BankLine.reason, BankLine.created_by, BankLine.truck_case_id, running_expr)
                 .where(*line_filters, *period_conditions))
    if limit:
        line_stmt = line_stmt.limit(limit + 1)
    line_rows = db.execute(line_stmt.order_by(BankLine.occurred_at, BankLine.created_at, BankLine.id)).all()
    enforce_report_limit(len(line_rows), "تراکنش بانکی")
    creator_ids = {row.created_by for row in line_rows if row.created_by}
    names = ({u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(creator_ids))).all()}
             if creator_ids else {})
    opening = {b.account_title: int(b.opening_balance_rial or 0) for b in accounts}
    running_start: dict[str, int] = {}
    closing_movements: dict[str, int] = {}
    period_credit: dict[str, int] = {}
    period_debit: dict[str, int] = {}
    all_movements: dict[str, int] = {}
    for b in accounts:
        summary = summaries.get(b.account_title)
        before = int(summary.before_from or 0) if summary is not None else 0
        running_start[b.account_title] = opening[b.account_title] + before
        closing_movements[b.account_title] = int(summary.through_to or 0) if summary is not None else 0
        period_credit[b.account_title] = int(summary.period_credit or 0) if summary is not None else 0
        period_debit[b.account_title] = int(summary.period_debit or 0) if summary is not None else 0
        all_movements[b.account_title] = int(summary.all_movement or 0) if summary is not None else 0

    lines = []
    line_case_ids: dict[str, str | None] = {}
    for row in line_rows:
        debit = int(row.debit_rial or 0); credit = int(row.credit_rial or 0)
        line_case_ids[row.id] = row.truck_case_id
        lines.append({"id": row.id, "bank_account": row.bank_account,
                      "date_jalali": stored_jalali_date(row.occurred_at), "time": stored_local_time(row.occurred_at),
                      "description": row.description, "reference": row.reference,
                      "debit_rial": debit, "credit_rial": credit, "title": row.title, "reason": row.reason,
                      "created_by_name": names.get(row.created_by),
                      "balance_after_rial": running_start.get(row.bank_account, opening.get(row.bank_account, 0))
                      + int(row.running_movement or 0)})

    # Payment lines made by batch acknowledgement carry plate, owner and expense details.
    case_ids = {cid for cid in line_case_ids.values() if cid}
    case_numbers = {number for line in lines
                    if not line_case_ids[line["id"]] and (number := payment_case_number(line["title"], line["description"]))}
    conditions = []
    if case_ids: conditions.append(TruckCase.id.in_(case_ids))
    if case_numbers: conditions.append(TruckCase.case_number.in_(case_numbers))
    linked_cases = db.execute(
        select(TruckCase.id, TruckCase.case_number, TruckCase.tractor_plate, CargoOwner.name.label("owner_name"))
        .select_from(TruckCase).outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
        .where(or_(*conditions))).all() if conditions else []
    cases_by_id = {row.id: row for row in linked_cases}
    cases_by_number = {row.case_number: row for row in linked_cases}
    expenses_by_case: dict[str, list] = {}
    for expense in (db.execute(
            select(Expense.truck_case_id, Expense.category_name_snapshot, Expense.expense_type_snapshot,
                   Expense.description, Expense.occurred_at, Expense.amount_rial)
            .where(Expense.truck_case_id.in_(list(cases_by_id)), Expense.is_deleted.is_(False))
            .order_by(Expense.occurred_at, Expense.created_at)).all() if cases_by_id else []):
        expenses_by_case.setdefault(expense.truck_case_id, []).append(expense)
    expense_items = []
    for line in lines:
        case = (cases_by_id.get(line_case_ids[line["id"]] or "")
                or cases_by_number.get(payment_case_number(line["title"], line["description"]) or ""))
        if not case:
            line.update({"case_number": None, "tractor_plate": None, "owner_name": None})
            continue
        owner_name = case.owner_name
        line.update({"case_number": case.case_number, "tractor_plate": case.tractor_plate,
                     "owner_name": owner_name})
        for expense in expenses_by_case.get(case.id, []):
            expense_items.append({
                "bank_account": line["bank_account"], "line_date_jalali": line["date_jalali"],
                "line_time": line["time"], "reference": line["reference"],
                "case_number": case.case_number, "tractor_plate": case.tractor_plate, "owner_name": owner_name,
                "category_name": expense.category_name_snapshot, "expense_type": expense.expense_type_snapshot,
                "expense_date_jalali": stored_jalali_date(expense.occurred_at), "expense_time": stored_local_time(expense.occurred_at),
                "description": expense.description, "amount_rial": int(expense.amount_rial or 0),
            })

    account_items = []
    for b in accounts:
        opening_balance = opening[b.account_title]
        account_items.append({
            **bank_dict(b), "opening_balance_rial": opening_balance,
            "period_credit_rial": period_credit[b.account_title],
            "period_debit_rial": period_debit[b.account_title],
            "closing_balance_rial": opening_balance + closing_movements[b.account_title],
            "balance_rial": opening_balance + all_movements[b.account_title],
        })
    totals = {key: sum(int(a[key] or 0) for a in account_items) for key in
              ("opening_balance_rial", "period_credit_rial", "period_debit_rial", "closing_balance_rial", "balance_rial")}
    return {"available_accounts": available, "accounts": account_items, "lines": lines,
            "expense_items": expense_items, "totals": totals}


@router.get("/reports/bank-accounts")
def report_bank_accounts(from_date: datetime | None = None, to_date: datetime | None = None,
                         bank_account: str | None = Query(default=None, max_length=120),
                         db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    return _bank_report(db, from_date, to_date, bank_account, user)


@router.get("/reports/bank-accounts/export.xlsx")
def export_bank_report_xlsx(from_date: datetime | None = None, to_date: datetime | None = None,
                            bank_account: str | None = Query(default=None, max_length=120),
                            db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    report = _bank_report(db, from_date, to_date, bank_account, user)
    wb = _StreamingWorkbook(load_labels(db)); ws = wb.active; ws.title = "Accounts"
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
                     "debit_rial", "credit_rial", "balance_after_rial", "reason", "created_by",
                     "case_number", "tractor_plate", "owner_name"])
    for line in report["lines"]:
        lines_ws.append([line["id"], safe_excel_text(line["bank_account"]), line["date_jalali"], line["time"],
                         safe_excel_text(line["title"]), safe_excel_text(line["description"]), safe_excel_text(line["reference"]),
                         line["debit_rial"], line["credit_rial"], line["balance_after_rial"],
                         safe_excel_text(line["reason"]), safe_excel_text(line["created_by_name"]),
                         safe_excel_text(line.get("case_number")), safe_excel_text(line.get("tractor_plate")),
                         safe_excel_text(line.get("owner_name"))])
    expenses_ws = wb.create_sheet("Expenses")
    expenses_ws.append(["bank_account", "line_date_jalali", "line_time", "reference", "case_number", "tractor_plate",
                        "owner_name", "expense_date_jalali", "expense_time", "category_name", "expense_type",
                        "description", "amount_rial"])
    for item in report["expense_items"]:
        expenses_ws.append([safe_excel_text(item["bank_account"]), item["line_date_jalali"], item["line_time"],
                            safe_excel_text(item["reference"]), safe_excel_text(item["case_number"]),
                            safe_excel_text(item["tractor_plate"]), safe_excel_text(item["owner_name"]),
                            item["expense_date_jalali"], item["expense_time"], safe_excel_text(item["category_name"]),
                            safe_excel_text(item["expense_type"]), safe_excel_text(item["description"]),
                            item["amount_rial"]])
    _format_report_sheet(ws)
    _format_report_sheet(lines_ws)
    _format_report_sheet(expenses_ws)
    filename = f"Gomrok-bank-accounts-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/reports/bank-accounts/export.pdf")
def export_bank_report_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                           bank_account: str | None = Query(default=None, max_length=120),
                           db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    report = _bank_report(db, from_date, to_date, bank_account, user)
    if not report["accounts"]:
        raise HTTPException(404, "حساب بانکی برای گزارش یافت نشد")
    range_label = _report_range_label(from_date, to_date)
    account_label = bank_account or "همه حساب‌ها"
    return _report_pdf(db, "bank-accounts",
                       lambda: build_bank_report_pdf(report, range_label, account_label, _report_prepared_at()))


def _reconciliation_report(db: Session, user: User, bank_account: str | None,
                           from_date: datetime | None, to_date: datetime | None) -> dict:
    validate_report_range(from_date, to_date)
    params = {"from_date": from_date.isoformat() if from_date else None,
              "to_date": to_date.isoformat() if to_date else None, "bank_account": bank_account}
    return cached_summary(db, "bank-reconciliation", user, params,
                          lambda: build_reconciliation_report(db, bank_account, from_date, to_date))


@router.get("/reports/bank-reconciliation")
def report_bank_reconciliation(from_date: datetime | None = None, to_date: datetime | None = None,
                               bank_account: str | None = Query(default=None, max_length=120),
                               db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    return _reconciliation_report(db, user, bank_account, from_date, to_date)


@router.post("/reports/bank-reconciliation/auto-match")
def auto_match_bank_reconciliation(from_date: datetime | None = None, to_date: datetime | None = None,
                                   bank_account: str | None = Query(default=None, max_length=120),
                                   db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    validate_report_range(from_date, to_date)
    return auto_match_reconciliations(db, user, bank_account, from_date, to_date)


@router.post("/reports/bank-reconciliation/match")
def manual_match_bank_reconciliation(data: BankReconcileManualIn, db: Session = Depends(get_db),
                                    user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    return manual_match_reconciliation(db, user, data.bank_line_id, data.expense_ids)


@router.delete("/reports/bank-reconciliation/match/{bank_line_id}")
def unmatch_bank_reconciliation(bank_line_id: str, db: Session = Depends(get_db),
                                user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    return unmatch_reconciliation(db, user, bank_line_id)


@router.get("/reports/bank-reconciliation/export.xlsx")
def export_bank_reconciliation_xlsx(from_date: datetime | None = None, to_date: datetime | None = None,
                                    bank_account: str | None = Query(default=None, max_length=120),
                                    db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    report = _reconciliation_report(db, user, bank_account, from_date, to_date)
    summary = report["summary"]
    wb = _StreamingWorkbook(load_labels(db)); ws = wb.active; ws.title = "Summary"
    ws.append(["metric", "count", "total_rial"])
    ws.append(["bank_lines", summary["lines_count"], summary["lines_total_rial"]])
    ws.append(["matched_lines", summary["matched_lines_count"], summary["matched_lines_total_rial"]])
    ws.append(["unmatched_lines_without_invoice", summary["unmatched_lines_count"], summary["unmatched_lines_total_rial"]])
    ws.append(["expenses_without_statement", summary["without_statement_count"], summary["without_statement_total_rial"]])
    lines_ws = wb.create_sheet("BankLines")
    lines_ws.append(["line_id", "bank_account", "date_jalali", "time", "title", "description", "reference",
                     "debit_rial", "status", "match_type", "matched_by", "matched_date_jalali", "case_number",
                     "matched_expenses_count", "matched_expenses_total_rial"])
    matched_ws = wb.create_sheet("MatchedExpenses")
    matched_ws.append(["line_id", "bank_account", "line_date_jalali", "line_description", "line_debit_rial",
                       "expense_id", "case_number", "tractor_plate", "owner_name", "expense_date_jalali", "expense_time",
                       "category_name", "expense_type", "description", "amount_rial"])
    for line in report["lines"]:
        expenses = line["expenses"]
        lines_ws.append([line["id"], safe_excel_text(line["bank_account"]), line["date_jalali"], line["time"],
                         safe_excel_text(line["title"]), safe_excel_text(line["description"]), safe_excel_text(line["reference"]),
                         line["debit_rial"], line["status_label"], safe_excel_text(line["match_type_label"]),
                         safe_excel_text(line["matched_by_name"]), line["matched_at_jalali"], safe_excel_text(line["case_number"]),
                         len(expenses), sum(expense["amount_rial"] for expense in expenses) if expenses else None])
        line_description = " - ".join(x for x in (line["title"], line["description"]) if x) or None
        for expense in expenses:
            matched_ws.append([line["id"], safe_excel_text(line["bank_account"]), line["date_jalali"],
                               safe_excel_text(line_description), line["debit_rial"], safe_excel_text(expense["id"]),
                               safe_excel_text(expense["case_number"]), safe_excel_text(expense["tractor_plate"]),
                               safe_excel_text(expense["owner_name"]), expense["date_jalali"], expense["time"],
                               safe_excel_text(expense["category_name"]), safe_excel_text(expense["expense_type"]),
                               safe_excel_text(expense["description"]), expense["amount_rial"]])
    without_ws = wb.create_sheet("WithoutStatement")
    without_ws.append(["expense_id", "case_id", "case_number", "tractor_plate", "owner_name", "bank_account",
                       "category_name", "expense_type", "date_jalali", "time", "amount_rial", "description"])
    for item in report["without_statement"]:
        without_ws.append([item["id"], item["case_id"], safe_excel_text(item["case_number"]),
                           safe_excel_text(item["tractor_plate"]), safe_excel_text(item["owner_name"]),
                           safe_excel_text(item["bank_account"]), safe_excel_text(item["category_name"]),
                           safe_excel_text(item["expense_type"]), item["date_jalali"], item["time"],
                           item["amount_rial"], safe_excel_text(item["description"])])
    for sheet in (ws, lines_ws, matched_ws, without_ws):
        _format_report_sheet(sheet)
    filename = f"Gomrok-bank-reconciliation-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/reports/bank-reconciliation/export.pdf")
def export_bank_reconciliation_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                                   bank_account: str | None = Query(default=None, max_length=120),
                                   db: Session = Depends(get_db), user: User = Depends(require_roles("ADMIN", "ACCOUNTING"))):
    report = _reconciliation_report(db, user, bank_account, from_date, to_date)
    if not report["available_accounts"]:
        raise HTTPException(404, "حساب بانکی برای گزارش یافت نشد")
    range_label = _report_range_label(from_date, to_date)
    account_label = bank_account or "همه حساب‌ها"
    return _report_pdf(db, "bank-reconciliation",
                       lambda: build_bank_reconciliation_pdf(report, range_label, account_label, _report_prepared_at()))


def _data_health_report(db: Session) -> dict:
    report = check_data_health(db)
    enforce_report_limit(len(report["issues"]), "مورد مشکل")
    return report


@router.get("/reports/data-health")
def report_data_health(db: Session = Depends(get_db), user: User = Depends(require_roles(*FOLLOWUP_ROLES))):
    return _data_health_report(db)


@router.post("/reports/data-health/fix")
def fix_data_health(db: Session = Depends(get_db), user: User = Depends(require_roles(*ADMIN_ROLES))):
    return fix_simple_health_issues(db, user)


@router.get("/reports/data-health/export.xlsx")
def export_data_health_xlsx(db: Session = Depends(get_db),
                            user: User = Depends(require_roles(*FOLLOWUP_ROLES))):
    report = _data_health_report(db)
    wb = _StreamingWorkbook(load_labels(db))
    summary_ws = wb.active; summary_ws.title = "Summary"
    summary_ws.append(["kind", "kind_label", "fixable", "count"])
    for count in report["counts"]:
        summary_ws.append([count["key"], count["label"], count["fixable"], count["count"]])
    issues_ws = wb.create_sheet("Issues")
    issues_ws.append(["kind", "kind_label", "fixable", "entity_type", "entity_label", "entity_id", "reference", "message"])
    for issue in report["issues"]:
        issues_ws.append([issue["kind"], safe_excel_text(issue["kind_label"]), issue["fixable"],
                          issue["entity_type"], safe_excel_text(issue["entity_label"]), issue["entity_id"],
                          safe_excel_text(issue["reference"]), safe_excel_text(issue["message"])])
    for sheet in (summary_ws, issues_ws):
        _format_report_sheet(sheet)
    filename = f"Gomrok-data-health-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/reports/data-health/export.pdf")
def export_data_health_pdf(db: Session = Depends(get_db),
                           user: User = Depends(require_roles(*FOLLOWUP_ROLES))):
    report = _data_health_report(db)
    return _report_pdf(db, "data-health", lambda: build_data_health_pdf(report, _report_prepared_at()))


FOLLOWUP_EXCEL_HEADERS = ("followup_status", "followup_label", "promise_date_jalali", "reminder")


def _followup_excel_row(row: dict) -> list:
    return [row["followup_status"], safe_excel_text(row["followup_label"]),
            row["promise_date_jalali"], safe_excel_text(row["reminder"])]


def _followup_map(db: Session, target_type: str, keys: list[str] | None = None) -> dict[str, dict]:
    """Saved follow-ups of one target type, keyed by case id, owner id or 'none'."""
    if keys is not None and not keys:
        return {}
    query = select(ReceivableFollowUp).where(ReceivableFollowUp.target_type == target_type)
    if keys is not None:
        query = query.where(ReceivableFollowUp.target_key.in_(keys))
    return {record.target_key: followup_fields(record.status, record.promise_date_jalali, record.reminder)
            for record in db.scalars(query)}


def _expense_totals(db: Session, case_ids: list[str]) -> dict[str, int]:
    """Sum of active expenses per case id."""
    if not case_ids:
        return {}
    return {case_id: int(amount or 0) for case_id, amount in db.execute(
        select(Expense.truck_case_id, func.sum(Expense.amount_rial))
        .where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))
        .group_by(Expense.truck_case_id)).all()}


def _receipt_totals(db: Session, case_ids: list[str]) -> dict[str, int]:
    """Sum of active receipts per case id."""
    if not case_ids:
        return {}
    return {case_id: int(amount or 0) for case_id, amount in db.execute(
        select(Receipt.truck_case_id, func.sum(Receipt.amount_rial))
        .where(Receipt.truck_case_id.in_(case_ids), Receipt.is_deleted.is_(False))
        .group_by(Receipt.truck_case_id)).all()}


def _receivables_aging_report(db: Session, user: User, as_of: datetime | None, owner_id: str | None = None,
                              bucket: str | None = None, query: str | None = None,
                              followup_status: str | None = None) -> dict:
    """Open case debts per cargo owner as of a date, with owner, bucket, text and follow-up filters."""
    as_of_dt = as_of or utcnow()
    params = {"as_of": stored_jalali_date(as_of_dt), "owner_id": owner_id, "bucket": bucket,
              "query": (query or "").strip(), "followup_status": followup_status}

    def build() -> dict:
        as_of_jalali = stored_jalali_date(as_of_dt) or ""
        cases = _report_cases(db, user, None, None, [])
        case_ids = [c.id for c in cases]
        expense_totals = _expense_totals(db, case_ids)
        receipt_totals = _receipt_totals(db, case_ids)
        rows = [{"case_id": c.id, "case_number": c.case_number, "tractor_plate": c.tractor_plate,
                 "owner_id": c.cargo_owner_id,
                 "owner_name": c.cargo_owner.name if c.cargo_owner else "بدون صاحب بار",
                 "entry_date": stored_local(c.entry_at).date(),
                 "entry_date_jalali": stored_jalali_date(c.entry_at),
                 "expenses_rial": expense_totals.get(c.id, 0),
                 "receipts_rial": receipt_totals.get(c.id, 0)} for c in cases]
        return build_receivables_aging(rows, stored_local(as_of_dt).date(), as_of_jalali, DUE_DAYS, owner_id, bucket, query,
                                       followup_status,
                                       _followup_map(db, TARGET_CASE, case_ids), _followup_map(db, TARGET_OWNER))

    return cached_summary(db, "receivables-aging", user, params, build)


AGING_BUCKET_PATTERN = "^(" + "|".join(BUCKET_COLUMNS) + ")$"


def _aging_query(as_of: datetime | None = None,
                 owner_id: str | None = Query(default=None, max_length=36),
                 bucket: str | None = Query(default=None, pattern=AGING_BUCKET_PATTERN),
                 q: str | None = Query(default=None, max_length=80),
                 followup_status: str | None = Query(default=None, pattern=FOLLOWUP_STATUS_PATTERN)) -> dict:
    """Query filters shared by the aging report and its Excel and PDF exports."""
    return {"as_of": as_of, "owner_id": owner_id, "bucket": bucket, "query": q, "followup_status": followup_status}


@router.get("/reports/receivables-aging")
def report_receivables_aging(filters: dict = Depends(_aging_query), db: Session = Depends(get_db),
                             user: User = Depends(get_current_user)):
    return _receivables_aging_report(db, user, **filters)


@router.get("/reports/receivables-aging/export.xlsx")
def export_receivables_aging_xlsx(filters: dict = Depends(_aging_query), db: Session = Depends(get_db),
                                  user: User = Depends(get_current_user)):
    aging = _receivables_aging_report(db, user, **filters)
    labels = {item["key"]: item["label"] for item in aging["buckets"]}
    wb = _StreamingWorkbook(load_labels(db))
    owners_ws = wb.active; owners_ws.title = "Owners"
    owners_ws.append(["owner_id", "owner_name", "case_count", "debt_rial", "overdue_rial",
                      "oldest_days", *BUCKET_COLUMNS, *FOLLOWUP_EXCEL_HEADERS])
    for owner in aging["owners"]:
        owners_ws.append([owner["owner_id"], safe_excel_text(owner["owner_name"]), owner["case_count"],
                          owner["debt_rial"], owner["overdue_rial"], owner["oldest_days"],
                          *[owner["buckets"][key] for key in BUCKET_COLUMNS], *_followup_excel_row(owner)])
    owner_totals = aging["owner_totals"]
    owners_ws.append([None, "جمع", owner_totals["case_count"], owner_totals["debt_rial"], owner_totals["overdue_rial"], None,
                      *[owner_totals["buckets"][key] for key in BUCKET_COLUMNS],
                      *([None] * len(FOLLOWUP_EXCEL_HEADERS))])
    cases_ws = wb.create_sheet("Cases")
    cases_ws.append(["case_id", "case_number", "tractor_plate", "owner_id", "owner_name", "entry_date_jalali",
                     "age_days", "bucket", "bucket_label", "expenses_rial", "receipts_rial", "debt_rial", "overdue",
                     *FOLLOWUP_EXCEL_HEADERS])
    for row in aging["cases"]:
        cases_ws.append([row["case_id"], safe_excel_text(row["case_number"]), safe_excel_text(row["tractor_plate"]),
                         row["owner_id"], safe_excel_text(row["owner_name"]), row["entry_date_jalali"],
                         row["age_days"], row["bucket"], labels[row["bucket"]],
                         row["expenses_rial"], row["receipts_rial"], row["debt_rial"],
                         "TRUE" if row["overdue"] else "FALSE", *_followup_excel_row(row)])
    _format_report_sheet(owners_ws)
    _format_report_sheet(cases_ws)
    filename = f"Gomrok-receivables-aging-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/reports/receivables-aging/export.pdf")
def export_receivables_aging_pdf(filters: dict = Depends(_aging_query), db: Session = Depends(get_db),
                                 user: User = Depends(get_current_user)):
    aging = _receivables_aging_report(db, user, **filters)
    return _report_pdf(db, "receivables-aging",
                       lambda: build_receivables_aging_pdf(aging, aging["as_of_jalali"], _report_prepared_at()))


def _case_profit_report(db: Session, user: User, from_date: datetime | None, to_date: datetime | None,
                        owner_id: str | None) -> dict:
    """Per-case fixed/variable expenses, receipts, balance and margin for the visible cases."""
    params = {"from_date": from_date.isoformat() if from_date else None,
              "to_date": to_date.isoformat() if to_date else None, "owner_id": owner_id}
    return cached_summary(db, "case-profit", user, params,
                          lambda: _case_profit_data(db, user, from_date, to_date, owner_id))


def _case_profit_data(db: Session, user: User, from_date: datetime | None, to_date: datetime | None,
                      owner_id: str | None) -> dict:
    cases = _report_cases(db, user, from_date, to_date, [])
    case_ids = [c.id for c in cases]
    split: dict[str, dict[str, int]] = {"FIXED": {}, "VARIABLE": {}}
    if case_ids:
        for case_id, kind, amount in db.execute(
                select(Expense.truck_case_id, Expense.expense_type_snapshot, func.sum(Expense.amount_rial))
                .where(Expense.truck_case_id.in_(case_ids), Expense.is_deleted.is_(False))
                .group_by(Expense.truck_case_id, Expense.expense_type_snapshot)).all():
            if kind in split:
                split[kind][case_id] = int(amount or 0)
    receipt_totals = _receipt_totals(db, case_ids)
    rows = [{"case_id": c.id, "case_number": c.case_number, "tractor_plate": c.tractor_plate,
             "owner_id": c.cargo_owner_id,
             "owner_name": c.cargo_owner.name if c.cargo_owner else "بدون صاحب بار",
             "entry_date_jalali": stored_jalali_date(c.entry_at),
             "fixed_rial": split["FIXED"].get(c.id, 0), "variable_rial": split["VARIABLE"].get(c.id, 0),
             "receipts_rial": int(receipt_totals.get(c.id, 0) or 0)} for c in cases]
    return build_case_profit(rows, _report_range_label(from_date, to_date), owner_id,
                             _followup_map(db, TARGET_CASE, case_ids))


@router.get("/reports/case-profit")
def report_case_profit(from_date: datetime | None = None, to_date: datetime | None = None,
                       owner_id: str | None = Query(default=None, max_length=36),
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _case_profit_report(db, user, from_date, to_date, owner_id)


@router.get("/reports/case-profit/export.xlsx")
def export_case_profit_xlsx(from_date: datetime | None = None, to_date: datetime | None = None,
                            owner_id: str | None = Query(default=None, max_length=36),
                            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = _case_profit_report(db, user, from_date, to_date, owner_id)
    wb = _StreamingWorkbook(load_labels(db)); ws = wb.active
    ws.title = "Cases"
    ws.append(["case_id", "case_number", "tractor_plate", "owner_id", "owner_name", "entry_date_jalali",
               "fixed_rial", "variable_rial", "expenses_rial", "receipts_rial", "balance_rial",
               "margin_percent", "status", "status_label", *FOLLOWUP_EXCEL_HEADERS])
    for row in report["cases"]:
        ws.append([row["case_id"], safe_excel_text(row["case_number"]), safe_excel_text(row["tractor_plate"]),
                   row["owner_id"], safe_excel_text(row["owner_name"]), row["entry_date_jalali"],
                   row["fixed_rial"], row["variable_rial"], row["expenses_rial"], row["receipts_rial"],
                   row["balance_rial"], row["margin_percent"], row["status"], safe_excel_text(row["status_label"]),
                   *_followup_excel_row(row)])
    totals = report["totals"]
    ws.append([None, "جمع", None, None, None, None, totals["fixed_rial"], totals["variable_rial"],
               totals["expenses_rial"], totals["receipts_rial"], totals["balance_rial"],
               totals["margin_percent"], None, None, *([None] * len(FOLLOWUP_EXCEL_HEADERS))])
    _format_report_sheet(ws)
    filename = f"Gomrok-case-profit-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/reports/case-profit/export.pdf")
def export_case_profit_pdf(from_date: datetime | None = None, to_date: datetime | None = None,
                           owner_id: str | None = Query(default=None, max_length=36),
                           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = _case_profit_report(db, user, from_date, to_date, owner_id)
    owner_label = report["filters"]["owner_name"] or "همه صاحبان بار"
    return _report_pdf(db, "case-profit",
                       lambda: build_case_profit_pdf(report, report["range_label"], owner_label, _report_prepared_at()))


def _breakdown_query(
        dimension: str = Query(default="cargo_type", pattern=BREAKDOWN_DIMENSION_PATTERN),
        q: str | None = Query(default=None, max_length=80),
        from_date: datetime | None = None,
        to_date: datetime | None = None) -> dict:
    return {"dimension": dimension, "query": q, "from_date": from_date, "to_date": to_date}


def _case_breakdown_grouped_rows(db: Session, user: User, dimension: str, from_date: datetime | None,
                                 to_date: datetime | None) -> list[dict]:
    """Visible-case counts and sums grouped by one dimension in SQL."""
    validate_report_range(from_date, to_date)
    conditions = _case_scope_conditions(user)
    if from_date: conditions.append(TruckCase.entry_at >= sql_bound(db, from_date))
    if to_date: conditions.append(TruckCase.entry_at <= sql_bound(db, to_date))
    enforce_report_limit(int(db.scalar(select(func.count(TruckCase.id)).where(*conditions)) or 0), "پرونده")
    expense_totals = (select(Expense.truck_case_id.label("case_id"),
                             func.coalesce(func.sum(Expense.amount_rial), 0).label("expenses_rial"))
                      .where(Expense.is_deleted.is_(False)).group_by(Expense.truck_case_id).subquery())
    receipt_totals = (select(Receipt.truck_case_id.label("case_id"),
                             func.coalesce(func.sum(Receipt.amount_rial), 0).label("receipts_rial"))
                      .where(Receipt.is_deleted.is_(False)).group_by(Receipt.truck_case_id).subquery())
    stmt = (select()
            .select_from(TruckCase)
            .outerjoin(expense_totals, TruckCase.id == expense_totals.c.case_id)
            .outerjoin(receipt_totals, TruckCase.id == receipt_totals.c.case_id))
    if dimension == "cargo_owner":
        stmt = stmt.outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
        label_column = CargoOwner.name
    elif dimension == "driver_name":
        stmt = stmt.outerjoin(Driver, TruckCase.driver_id == Driver.id)
        label_column = Driver.full_name
    elif dimension == "cargo_type":
        label_column = TruckCase.cargo_type
    else:
        label_column = TruckCase.tractor_plate
    label_expr = func.trim(label_column)
    stmt = (stmt.with_only_columns(
        label_expr.label("label"),
        func.count(TruckCase.id).label("case_count"),
        func.coalesce(func.sum(expense_totals.c.expenses_rial), 0).label("expenses_rial"),
        func.coalesce(func.sum(receipt_totals.c.receipts_rial), 0).label("receipts_rial"))
        .where(*conditions).group_by(label_expr))
    return [{"label": label, "case_count": int(case_count or 0),
             "expenses_rial": int(expenses or 0), "receipts_rial": int(receipts or 0)}
            for label, case_count, expenses, receipts in db.execute(stmt).all()]


def _case_breakdown_report(db: Session, user: User, dimension: str, query: str | None,
                           from_date: datetime | None, to_date: datetime | None) -> dict:
    params = {"dimension": dimension, "query": query or "",
              "from_date": from_date.isoformat() if from_date else None,
              "to_date": to_date.isoformat() if to_date else None}
    return cached_summary(db, "case-breakdown", user, params,
                          lambda: _case_breakdown_data(db, user, dimension, query, from_date, to_date))


def _case_breakdown_data(db: Session, user: User, dimension: str, query: str | None,
                         from_date: datetime | None, to_date: datetime | None) -> dict:
    rows = _case_breakdown_grouped_rows(db, user, dimension, from_date, to_date)
    return build_case_breakdown_from_groups(rows, dimension, query, _report_range_label(from_date, to_date))


@router.get("/reports/case-breakdown")
def report_case_breakdown(filters: dict = Depends(_breakdown_query),
                          db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _case_breakdown_report(db, user, **filters)


@router.get("/reports/case-breakdown/export.xlsx")
def export_case_breakdown_xlsx(filters: dict = Depends(_breakdown_query),
                               db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Excel workbook with one sheet per breakdown dimension; search and date filters apply to all sheets."""
    wb = _StreamingWorkbook(load_labels(db))
    for index, dimension in enumerate(BREAKDOWN_DIMENSIONS):
        rows = _case_breakdown_grouped_rows(db, user, dimension, filters["from_date"], filters["to_date"])
        report = build_case_breakdown_from_groups(rows, dimension, filters["query"])
        ws = wb.active if index == 0 else wb.create_sheet(dimension)
        ws.title = dimension
        ws.append([dimension, "case_count", "expenses_rial", "receipts_rial", "balance_rial", "avg_expense_rial"])
        for group in report["groups"]:
            ws.append([safe_excel_text(group["label"]), group["case_count"], group["expenses_rial"],
                       group["receipts_rial"], group["balance_rial"], group["avg_expense_rial"]])
        totals = report["totals"]
        ws.append(["جمع", totals["case_count"], totals["expenses_rial"], totals["receipts_rial"],
                   totals["balance_rial"], totals["avg_expense_rial"]])
        _format_report_sheet(ws)
    filename = f"Gomrok-case-breakdown-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/reports/case-breakdown/export.pdf")
def export_case_breakdown_pdf(filters: dict = Depends(_breakdown_query),
                              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    report = _case_breakdown_report(db, user, **filters)
    return _report_pdf(db, "case-breakdown", lambda: build_case_breakdown_pdf(report, _report_prepared_at()))


def _day_start(db: Session, day) -> datetime:
    """Start of a local day as a SQL bound: naive wall time on SQLite, aware instant elsewhere."""
    local_midnight = datetime(day.year, day.month, day.day, tzinfo=app_tz())
    if db.get_bind().dialect.name == "sqlite":
        return local_midnight.replace(tzinfo=None)
    return local_midnight.astimezone(timezone.utc)


def _dashboard_report(db: Session, user: User, period: str, anchor: datetime | None) -> dict:
    """Period cards with comparison to the previous month/year, a 12-month trend and open debt."""
    anchor_dt = anchor or utcnow()
    anchor_jalali = tuple(int(part) for part in (stored_jalali_date(anchor_dt) or "").split("/"))
    params = {"period": period, "anchor": list(anchor_jalali)}
    return cached_summary(db, "dashboard", user, params,
                          lambda: _build_dashboard_report(db, user, period, anchor_jalali))


def _build_dashboard_report(db: Session, user: User, period: str, anchor_jalali: tuple[int, int, int]) -> dict:
    current, previous, trend_months = dashboard_periods(period, anchor_jalali)
    conditions = _case_scope_conditions(user)
    ranges = {}
    for bounds in (current, previous, *trend_months):
        ranges[(bounds["start"], bounds["end"])] = (bounds["start"], bounds["end"])
    range_keys = list(ranges)
    range_bounds = [(start, _day_start(db, start), _day_start(db, end)) for start, end in range_keys]

    def bucket_values(model, time_column, amount_column, extra_conditions) -> dict:
        expressions = []
        for _start, start_bound, end_bound in range_bounds:
            in_bucket = and_(time_column >= start_bound, time_column < end_bound)
            value = 1 if amount_column is None else amount_column
            expressions.append(func.coalesce(func.sum(sql_case((in_bucket, value), else_=0)), 0))
        if model is TruckCase:
            stmt = select(*expressions).where(*extra_conditions)
        else:
            stmt = (select(*expressions).select_from(model)
                    .join(TruckCase, model.truck_case_id == TruckCase.id)
                    .where(model.is_deleted.is_(False), *extra_conditions))
        row = db.execute(stmt).one()
        return {key: int(value or 0) for key, value in zip(range_keys, row)}

    case_values = bucket_values(TruckCase, TruckCase.entry_at, None, conditions)
    expense_values = bucket_values(Expense, Expense.occurred_at, Expense.amount_rial, conditions)
    receipt_values = bucket_values(Receipt, Receipt.occurred_at, Receipt.amount_rial, conditions)

    def totals_for(bounds) -> dict:
        key = (bounds["start"], bounds["end"])
        return {"case_count": case_values[key], "expenses_rial": expense_values[key],
                "receipts_rial": receipt_values[key]}

    # Open debt is aggregated in SQL: only positive differences of active expenses and receipts,
    # for visible cases entered up to today, are loaded as a single number.
    today = stored_local(utcnow()).date()
    tomorrow_bound = _day_start(db, today + timedelta(days=1))
    expense_totals = select(Expense.truck_case_id.label("case_id"),
                            func.sum(Expense.amount_rial).label("expense_total")) \
        .join(TruckCase, Expense.truck_case_id == TruckCase.id) \
        .where(Expense.is_deleted.is_(False), *conditions, TruckCase.entry_at < tomorrow_bound) \
        .group_by(Expense.truck_case_id).subquery()
    receipt_totals = select(Receipt.truck_case_id.label("case_id"),
                            func.sum(Receipt.amount_rial).label("receipt_total")) \
        .join(TruckCase, Receipt.truck_case_id == TruckCase.id) \
        .where(Receipt.is_deleted.is_(False), *conditions, TruckCase.entry_at < tomorrow_bound) \
        .group_by(Receipt.truck_case_id).subquery()
    open_debt_expr = expense_totals.c.expense_total - func.coalesce(receipt_totals.c.receipt_total, 0)
    open_debt = db.scalar(select(func.coalesce(func.sum(open_debt_expr), 0))
                          .select_from(expense_totals)
                          .outerjoin(receipt_totals, expense_totals.c.case_id == receipt_totals.c.case_id)
                          .where(open_debt_expr > 0)) or 0
    return build_dashboard_from_aggregates(
        period, anchor_jalali, totals_for(current), totals_for(previous),
        {month["key"]: totals_for(month) for month in trend_months}, int(open_debt or 0))


def _dashboard_query(period: str = Query(default="month", pattern="^(month|year)$"),
                     anchor: datetime | None = None) -> dict:
    return {"period": period, "anchor": anchor}


@router.get("/reports/dashboard")
def report_dashboard(filters: dict = Depends(_dashboard_query), db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    return _dashboard_report(db, user, **filters)


def _dashboard_xlsx(report: dict, labels: dict[str, str] | None = None) -> Workbook:
    """Dashboard workbook: cards comparison, period ranges and 12-month trend with a bar chart."""
    current_label, previous_label = report["current"]["label"], report["previous"]["label"]
    wb = Workbook()
    cards_ws = wb.active; cards_ws.title = "Cards"
    cards_ws.append(["key", "label", "current_period", "current_value", "previous_period", "previous_value", "delta_percent"])
    for key, label, _kind in CARD_SPECS:
        card = report["cards"][key]
        has_previous = card["previous"] is not None
        cards_ws.append([key, label, current_label, card["value"], previous_label if has_previous else None,
                         card["previous"], card["delta_percent"]])
    periods_ws = wb.create_sheet("Periods")
    periods_ws.append(["role", "period", "label", "from_jalali", "to_jalali", "anchor_jalali"])
    periods_ws.append(["current", report["period"], current_label, report["current"]["from_jalali"],
                       report["current"]["to_jalali"], report["anchor_jalali"]])
    periods_ws.append(["previous", report["period"], previous_label, report["previous"]["from_jalali"],
                       report["previous"]["to_jalali"], report["anchor_jalali"]])
    trend_ws = wb.create_sheet("Trend")
    trend_ws.append(["key", "label", "case_count", "expenses_rial", "receipts_rial"])
    for month in report["trend"]:
        trend_ws.append([month["key"], month["label"], month["case_count"], month["expenses_rial"],
                         month["receipts_rial"]])
    last_row = 1 + len(report["trend"])
    if last_row > 1:
        chart = BarChart()
        chart.type = "col"
        chart.style = 10
        chart.title = localize_text("نمودار روند ۱۲ ماه اخیر هزینه‌ها و واریزی‌ها", labels)
        chart.y_axis.title = "ریال"
        chart.x_axis.title = "ماه"
        chart.y_axis.numFmt = "#,##0"
        chart.y_axis.delete = False
        chart.x_axis.delete = False
        chart.y_axis.axPos = "l"
        chart.x_axis.axPos = "b"
        chart.legend.position = "t"
        chart.height = 8
        chart.width = 24
        chart.add_data(Reference(trend_ws, min_col=4, max_col=5, min_row=1, max_row=last_row), titles_from_data=True)
        category_ref = StrRef(f=f"'Trend'!$B$2:$B${last_row}")
        for series in chart.series:
            series.cat = AxDataSource(strRef=category_ref)
        if len(chart.series) >= 2:
            chart.series[0].tx = SeriesLabel(v=localize_text("هزینه‌ها", labels))
            chart.series[1].tx = SeriesLabel(v=localize_text("واریزی‌ها", labels))
            chart.series[0].graphicalProperties = GraphicalProperties(solidFill="DC2626", ln=LineProperties(noFill=True))
            chart.series[1].graphicalProperties = GraphicalProperties(solidFill="16A34A", ln=LineProperties(noFill=True))
        trend_ws.add_chart(chart, "G2")
    for sheet in (cards_ws, periods_ws, trend_ws):
        _format_report_sheet(sheet)
    for row in cards_ws.iter_rows(min_row=2):
        row[3].number_format = "#,##0"
        if isinstance(row[5].value, (int, float)):
            row[5].number_format = "#,##0"
        if isinstance(row[6].value, (int, float)):
            row[6].number_format = '0.0"%"'
    for (cell,) in trend_ws.iter_rows(min_row=2, min_col=3, max_col=3):
        cell.number_format = "#,##0"
    return wb


@router.get("/reports/dashboard/export.xlsx")
def export_dashboard_xlsx(filters: dict = Depends(_dashboard_query), db: Session = Depends(get_db),
                          user: User = Depends(get_current_user)):
    report = _dashboard_report(db, user, **filters)
    filename = f"Gomrok-dashboard-{file_stamp()}.xlsx"
    return _xlsx_response(_dashboard_xlsx(report, load_labels(db)), filename, db)


@router.get("/reports/dashboard/export.pdf")
def export_dashboard_pdf(filters: dict = Depends(_dashboard_query), db: Session = Depends(get_db),
                         user: User = Depends(get_current_user)):
    report = _dashboard_report(db, user, **filters)
    return _report_pdf(db, "dashboard", lambda: build_dashboard_pdf(report, _report_prepared_at()))


def _save_followup(db: Session, user: User, target_type: str, target_key: str, data: ReceivableFollowUpIn,
                   action: str, entity: str) -> dict:
    """Create or update one follow-up row, write the audit log and return the saved fields."""
    record = db.get(ReceivableFollowUp, (target_type, target_key))
    old = None if record is None else {"status": record.status, "promise_date_jalali": record.promise_date_jalali,
                                      "reminder": record.reminder}
    if record is None:
        record = ReceivableFollowUp(target_type=target_type, target_key=target_key)
        db.add(record)
    record.status = data.status
    record.promise_date_jalali = data.promise_date_jalali
    record.reminder = data.reminder
    record.updated_by = user.id
    record.updated_at = utcnow()
    result = followup_fields(record.status, record.promise_date_jalali, record.reminder)
    log_action(db, user.id, action, entity, target_key, old, result)
    db.commit()
    return result


@router.put("/reports/receivables-aging/follow-up/{case_id}")
def save_receivable_followup(case_id: str, data: ReceivableFollowUpIn, db: Session = Depends(get_db),
                             user: User = Depends(require_roles(*FOLLOWUP_ROLES))):
    """Save the collection follow-up of one case; the report and exports read this row."""
    case = db.get(TruckCase, case_id)
    if not case:
        raise HTTPException(404, "پرونده یافت نشد")
    require_case_access(user, case)
    return _save_followup(db, user, TARGET_CASE, case_id, data,
                          "UPDATE_RECEIVABLE_FOLLOWUP", "ReceivableFollowUp")


@router.put("/reports/receivables-aging/owner-follow-up/{owner_key}")
def save_owner_receivable_followup(owner_key: str, data: ReceivableFollowUpIn, db: Session = Depends(get_db),
                                   user: User = Depends(require_roles(*FOLLOWUP_ROLES))):
    """Save the collection follow-up of one cargo owner; owner_key is the owner id or 'none'."""
    if owner_key != "none" and not db.get(CargoOwner, owner_key):
        raise HTTPException(404, "صاحب بار یافت نشد")
    return _save_followup(db, user, TARGET_OWNER, owner_key, data,
                          "UPDATE_OWNER_RECEIVABLE_FOLLOWUP", "ReceivableFollowUp")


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
    return _report_pdf(db, "cases", lambda: build_cases_report_pdf(items, range_label, _report_prepared_at()))


def _format_report_sheet(ws) -> None:
    if getattr(ws, "format_on_write", False):
        return
    for cell in ws[1]: cell.font = Font(bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1E3A8A")
    apply_thousands_format(ws)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(max(max(len(str(c.value or "")) for c in col) + 2, 14), 48)


@router.get("/reports/export.xlsx")
def export_report_xlsx(report_type: str = Query(default="expenses", pattern="^(cases|expenses)$"),
                       from_date: datetime | None = None, to_date: datetime | None = None,
                       case_ids: str | None = Query(default=None),
                       db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    validate_report_range(from_date, to_date)
    wb = _StreamingWorkbook(load_labels(db)); ws = wb.active
    scope = _case_scope_conditions(user)
    if report_type == "cases":
        selected_ids = _parse_report_case_ids(case_ids)
        case_filters = list(scope)
        if from_date: case_filters.append(TruckCase.entry_at >= sql_bound(db, from_date))
        if to_date: case_filters.append(TruckCase.entry_at <= sql_bound(db, to_date))
        if selected_ids: case_filters.append(TruckCase.id.in_(selected_ids))
        count_stmt = select(func.count(TruckCase.id)).where(*case_filters)
        enforce_report_limit(int(db.scalar(count_stmt) or 0), "پرونده")
        expense_count = db.scalar(
            select(func.count(Expense.id)).select_from(Expense)
            .join(TruckCase, Expense.truck_case_id == TruckCase.id)
            .where(Expense.is_deleted.is_(False), *case_filters)) or 0
        enforce_report_limit(int(expense_count), "هزینه")
        ws.title = "Trucks"
        ws.append(["case_id", "case_number", "tractor_plate", "entry_date_jalali", "entry_time", "declaration_number", "status", "created_by",
                   "driver_name", "cargo_owner", "expense_count", "total_expenses_rial"])
        expense_totals = (select(Expense.truck_case_id.label("case_id"),
                                 func.count(Expense.id).label("expense_count"),
                                 func.coalesce(func.sum(Expense.amount_rial), 0).label("total_expenses_rial"))
                          .where(Expense.is_deleted.is_(False)).group_by(Expense.truck_case_id).subquery())
        trucks_stmt = (select(TruckCase.id, TruckCase.case_number, TruckCase.tractor_plate, TruckCase.entry_at,
                              TruckCase.declaration_number, TruckCase.status, TruckCase.created_by,
                              Driver.full_name.label("driver_name"), CargoOwner.name.label("owner_name"),
                              func.coalesce(expense_totals.c.expense_count, 0).label("expense_count"),
                              func.coalesce(expense_totals.c.total_expenses_rial, 0).label("total_expenses_rial"))
                       .select_from(TruckCase)
                       .outerjoin(Driver, TruckCase.driver_id == Driver.id)
                       .outerjoin(CargoOwner, TruckCase.cargo_owner_id == CargoOwner.id)
                       .outerjoin(expense_totals, TruckCase.id == expense_totals.c.case_id)
                       .where(*case_filters).order_by(TruckCase.entry_at.desc(), TruckCase.id))
        for row in db.execute(trucks_stmt).yield_per(500):
            ws.append([row.id, safe_excel_text(row.case_number), safe_excel_text(row.tractor_plate),
                       stored_jalali_date(row.entry_at), stored_local_time(row.entry_at),
                       safe_excel_text(row.declaration_number), row.status, row.created_by,
                       safe_excel_text(row.driver_name), safe_excel_text(row.owner_name),
                       int(row.expense_count or 0), int(row.total_expenses_rial or 0)])
        expense_ws = wb.create_sheet("Expenses")
        expense_ws.append(["expense_id", "client_uuid", "case_id", "case_number", "tractor_plate", "expense_category", "expense_type",
                           "amount_rial", "date_jalali", "time", "description", "created_by"])
        expense_stmt = (select(Expense.id, Expense.client_uuid, TruckCase.id.label("case_id"), TruckCase.case_number,
                               TruckCase.tractor_plate, Expense.category_name_snapshot, Expense.expense_type_snapshot,
                               Expense.amount_rial, Expense.occurred_at, Expense.description, Expense.created_by)
                        .select_from(Expense).join(TruckCase, Expense.truck_case_id == TruckCase.id)
                        .where(Expense.is_deleted.is_(False), *case_filters)
                        .order_by(TruckCase.entry_at.desc(), TruckCase.id, Expense.occurred_at, Expense.created_at))
        for row in db.execute(expense_stmt).yield_per(500):
            expense_ws.append([row.id, row.client_uuid, row.case_id, safe_excel_text(row.case_number),
                               safe_excel_text(row.tractor_plate), safe_excel_text(row.category_name_snapshot),
                               row.expense_type_snapshot, row.amount_rial, stored_jalali_date(row.occurred_at),
                               stored_local_time(row.occurred_at), safe_excel_text(row.description), row.created_by])
        _format_report_sheet(ws)
        _format_report_sheet(expense_ws)
    else:
        ws.title = "Expenses"
        ws.append(["expense_id", "client_uuid", "case_id", "case_number", "tractor_plate", "expense_category", "expense_type", "amount_rial", "date_jalali", "time", "description", "created_by"])
        expense_filters = [Expense.is_deleted.is_(False), *scope]
        if from_date: expense_filters.append(Expense.occurred_at >= sql_bound(db, from_date))
        if to_date: expense_filters.append(Expense.occurred_at <= sql_bound(db, to_date))
        count_stmt = (select(func.count(Expense.id)).select_from(Expense)
                      .join(TruckCase, Expense.truck_case_id == TruckCase.id).where(*expense_filters))
        enforce_report_limit(int(db.scalar(count_stmt) or 0), "هزینه")
        stmt = (select(Expense.id, Expense.client_uuid, TruckCase.id.label("case_id"), TruckCase.case_number,
                       TruckCase.tractor_plate, Expense.category_name_snapshot, Expense.expense_type_snapshot,
                       Expense.amount_rial, Expense.occurred_at, Expense.description, Expense.created_by)
                .select_from(Expense).join(TruckCase, Expense.truck_case_id == TruckCase.id)
                .where(*expense_filters).order_by(Expense.occurred_at.desc()))
        for row in db.execute(stmt).yield_per(500):
            ws.append([row.id, row.client_uuid, row.case_id, safe_excel_text(row.case_number),
                       safe_excel_text(row.tractor_plate), safe_excel_text(row.category_name_snapshot),
                       row.expense_type_snapshot, row.amount_rial, stored_jalali_date(row.occurred_at),
                       stored_local_time(row.occurred_at), safe_excel_text(row.description), row.created_by])
        _format_report_sheet(ws)
    filename = f"Gomrok-{report_type}-{file_stamp()}.xlsx"
    return _xlsx_response(wb, filename, db)


@router.get("/accounting/batches")
def list_batches(tag: str | None = Query(default=None, max_length=40), recipient_id: str | None = None,
                 page: int | None = Query(default=None, ge=1), page_size: int | None = Query(default=None, ge=1, le=200),
                 db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    paged, resolved_page, resolved_size, resolved_offset = page_window(page, page_size, 200, 0)
    stmt = select(ExportBatch)
    if user.role == "ACCOUNTING":
        # Each accountant sees only their own inbox.
        stmt = stmt.where(ExportBatch.recipient_id == user.id)
    else:
        # A recorder sees only the batches they sent, like the accountant's own-inbox rule.
        if user.role == "RECORDER": stmt = stmt.where(ExportBatch.created_by == user.id)
        if recipient_id: stmt = stmt.where(ExportBatch.recipient_id == recipient_id)
    if not paged:
        batches = db.scalars(stmt.order_by(ExportBatch.created_at.desc()).limit(200)).all()
        result = _batch_summaries(db, batches)
        if tag:
            result = [b for b in result if tag.strip() in b["tags"]]
        return result
    if tag:
        # Tags are a JSON list; filter exactly before slicing for the requested page.
        wanted = tag.strip()
        all_batches = db.scalars(stmt.order_by(ExportBatch.created_at.desc())).all()
        matching = [b for b in all_batches if wanted in parse_tags(b.tags)]
        total = len(matching)
        page_batches = matching[resolved_offset:resolved_offset + resolved_size]
    else:
        total = db.scalar(stmt.with_only_columns(func.count(ExportBatch.id)).order_by(None)) or 0
        page_batches = db.scalars(stmt.order_by(ExportBatch.created_at.desc())
                                  .offset(resolved_offset).limit(resolved_size)).all()
    return page_result(_batch_summaries(db, page_batches), total, resolved_page, resolved_size)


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
            "acknowledged_by_name": names.get(b.acknowledged_by),
            "recipient_id": b.recipient_id, "recipient_name": names.get(b.recipient_id), "sender_name": names.get(b.created_by),
            "tags": parse_tags(b.tags), "notes": b.notes, "case_count": case_count,
            "transferred_at": b.transferred_at, "transferred_by_name": names.get(b.transferred_by),
            "pc_acknowledged_at": b.pc_acknowledged_at, "pc_acknowledged_by_name": names.get(b.pc_acknowledged_by),
            "date_jalali": jalali_date(b.created_at), "time": local_time(b.created_at)}


def _batch_summaries(db: Session, batches: list[ExportBatch]) -> list[dict]:
    names = {u.id: u.full_name for u in db.scalars(select(User)).all()}
    counts = dict(db.execute(select(ExportBatchItem.export_batch_id, func.count())
                             .group_by(ExportBatchItem.export_batch_id)).all())
    return [batch_summary(b, names, counts.get(b.id, 0)) for b in batches]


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
        sheets["BankLines"].append([line.id, safe_excel_text(line.bank_account), stored_jalali_date(line.occurred_at),
                                    stored_local_time(line.occurred_at), safe_excel_text(line.description), safe_excel_text(line.reference),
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
                    safe_excel_text(driver.mobile) if driver else None, safe_excel_text(owner.name) if owner else None, stored_jalali_date(case.entry_at), stored_local_time(case.entry_at),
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
                                       stored_jalali_date(r.occurred_at), stored_local_time(r.occurred_at), safe_excel_text(r.description),
                                       safe_excel_text(receipt_creator.full_name if receipt_creator else r.created_by)])
        for e in expenses:
            creator = db.get(User, e.created_by)
            expenses_sheet.append([e.id, e.client_uuid, case.id, safe_excel_text(case.case_number), safe_excel_text(case.tractor_plate), safe_excel_text(e.category_name_snapshot),
                        e.expense_type_snapshot, e.amount_rial, as_float(e.amount_usd),
                        stored_jalali_date(e.occurred_at), stored_local_time(e.occurred_at), safe_excel_text(e.description),
                        safe_excel_text(creator.full_name if creator else e.created_by), safe_excel_text(e.bank_account),
                        safe_excel_text(owner.name) if owner else None])
            all_expenses.append(e)
        for index, a in enumerate(attachments, start=1):
            path = attachment_file_path(db, case, a.stored_name)
            original_basename = sanitize_filename(a.original_name, f"document{Path(a.stored_name or '').suffix}")
            unique_filename = f"{file_stamp(a.uploaded_at)}_{a.id[:8]}_{original_basename}"
            export_name = f"Documents/{case.case_number}/" + (f"TruckDocuments/{index:03d}_{unique_filename}" if not a.expense_id else f"{next((f'EXP-{i:04d}' for i, e in enumerate(expenses, 1) if e.id == a.expense_id), 'EXP-0000')}/{unique_filename}")
            documents.append([a.id, case.id, a.expense_id, safe_excel_text(a.original_name), safe_excel_text(export_name), a.content_type, a.size_bytes])
            all_docs.append({"attachment_id": a.id, "case_id": case.id, "expense_id": a.expense_id, "original_filename": a.original_name, "export_filename": export_name, "content_type": a.content_type, "size_bytes": a.size_bytes, "sha256": a.checksum})
            if path and path.is_file(): manifest_files.append((path, export_name))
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
    _localize_workbook(wb, load_labels(db))
    output = io.BytesIO(); wb.save(output)
    manifest = {"schema_version": "1.1", "source": "GOMROK SOFT", "batch_number": batch.batch_number, "created_at": batch.created_at.isoformat(),
                "currency": "IRR", "case_count": len(cases), "expense_count": len(all_expenses), "total_amount_rial": total,
                "worksheets": headers, "workbook": "Accounting.xlsx",
                "cases": [{"id": c.id, "case_number": c.case_number, "tractor_plate": c.tractor_plate} for c in cases], "documents": all_docs}
    return output.getvalue(), manifest_files, manifest


def deliver_to_accounting_inbox(batch_number: str, archive_path: Path, db: Session | None = None) -> None:
    """Copy a verified export ZIP into the shared accounting inbox. Never fails the export."""
    inbox_dir = tenant_inbox_dir(db)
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
            deliver_to_accounting_inbox(existing_batch.batch_number, Path(existing_batch.archive_path), db)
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
            stored_path = attachment_file_path(db, case, attachment.stored_name)
            if not stored_path or not stored_path.is_file():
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
    export_dir = tenant_export_dir(db)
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

    deliver_to_accounting_inbox(batch_number, archive_path, db)
    return FileResponse(str(archive_path), media_type="application/zip", filename=f"{batch_number}.zip",
                        headers={"X-Export-Batch-Id": batch.id, "X-Export-Batch-Number": batch_number,
                                 "X-Export-SHA256": batch.archive_sha256 or ""})


def _validate_export_job_request(db: Session, user: User, data: ExportIn, idempotency_key: str | None):
    """Validate a queued export request before it waits in the queue."""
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
    cases = db.scalars(select(TruckCase).where(TruckCase.id.in_(case_ids))).all()
    if len(cases) != len(case_ids) or (user.role == "RECORDER" and any(c.created_by != user.id for c in cases)):
        raise HTTPException(404, "یک یا چند پرونده یافت نشد")
    invalid = [c.case_number for c in cases if c.status != "READY_FOR_ACCOUNTING"]
    if invalid:
        raise HTTPException(409, {"message": "فقط پرونده‌های آماده حسابداری قابل ارسال هستند", "cases": invalid})
    for case in cases:
        for attachment in db.scalars(select(Attachment).where(Attachment.truck_case_id == case.id)).all():
            stored_path = attachment_file_path(db, case, attachment.stored_name)
            if not stored_path or not stored_path.is_file():
                raise HTTPException(409, f"سند {attachment.original_name} روی سرور موجود نیست؛ بسته صادر نشد")
    return recipient, tags, case_ids


def execute_accounting_export_job(db: Session, job: ExportJob) -> dict:
    """Worker entry point: run the existing accounting export builder for one queued job."""
    user = db.get(User, job.created_by)
    if not user or not user.is_active:
        raise HTTPException(409, "کاربر ایجادکننده این خروجی غیرفعال یا حذف شده است")
    try:
        data = ExportIn.model_validate_json(job.payload)
    except ValidationError as exc:
        raise HTTPException(422, "داده‌های کار خروجی معتبر نیست") from exc
    response = create_export(data=data, idempotency_key=job.idempotency_key, db=db, user=user)
    headers = response.headers
    return {"batch_id": headers.get("x-export-batch-id"), "batch_number": headers.get("x-export-batch-number"),
            "archive_sha256": headers.get("x-export-sha256")}


def _export_job_for(db: Session, user: User, job_id: str) -> ExportJob:
    job = db.get(ExportJob, job_id)
    if job is None or (user.role == "RECORDER" and job.created_by != user.id):
        raise HTTPException(404, "کار خروجی یافت نشد")
    return job


@router.post("/accounting/export/jobs", status_code=202)
def create_export_job(data: ExportIn, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                      db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_SEND_ROLES))):
    """Queue a heavy accounting export; the worker builds the ZIP in the background."""
    recipient, tags, case_ids = _validate_export_job_request(db, user, data, idempotency_key)
    payload = {**data.model_dump(mode="json"), "tags": tags}
    job, created = enqueue_job(db, "accounting_export", payload, user, idempotency_key)
    if created:
        log_action(db, user.id, "ENQUEUE_EXPORT", "ExportJob", job.id,
                   new_value={"kind": "accounting_export", "cases": len(case_ids), "recipient_id": recipient.id})
        db.commit()
    return job_dict(job)


@router.get("/accounting/export/jobs")
def list_export_jobs(page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=200),
                     db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    stmt = select(ExportJob)
    if user.role == "RECORDER":
        stmt = stmt.where(ExportJob.created_by == user.id)
    total = db.scalar(stmt.with_only_columns(func.count(ExportJob.id)).order_by(None)) or 0
    jobs = db.scalars(stmt.order_by(ExportJob.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return page_result([job_dict(job) for job in jobs], total, page, page_size)


@router.get("/accounting/export/jobs/{job_id}")
def read_export_job(job_id: str, db: Session = Depends(get_db),
                    user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    return job_dict(_export_job_for(db, user, job_id))


@router.get("/accounting/export/jobs/{job_id}/download")
def download_export_job(job_id: str, db: Session = Depends(get_db),
                        user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    job = _export_job_for(db, user, job_id)
    if job.status != "DONE":
        raise HTTPException(409, "خروجی هنوز آماده نیست")
    try:
        result = json.loads(job.result or "{}")
    except ValueError:
        result = {}
    batch_id = result.get("batch_id")
    if not batch_id:
        raise HTTPException(404, "فایل بسته در مخزن موجود نیست")
    batch = get_batch_for(db, user, batch_id)
    if not batch.archive_path or not Path(batch.archive_path).is_file():
        raise HTTPException(404, "فایل بسته در مخزن موجود نیست؛ بازیابی پشتیبان لازم است")
    return FileResponse(batch.archive_path, media_type="application/zip", filename=f"{batch.batch_number}.zip",
                        headers={"X-Export-Batch-Id": batch.id, "X-Export-Batch-Number": batch.batch_number,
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
            d["bank_account"] = x.bank_account; d["sent_to_pc"] = bool(c.sent_to_pc); cases.append(d)
    return {**batch_summary(batch, names, len(items)), "cases": cases}


@router.get("/accounting/batches/{batch_id}/download")
def download_accounting_batch(batch_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTING_INBOX_ROLES))):
    batch = get_batch_for(db, user, batch_id)
    if not batch.archive_path or not Path(batch.archive_path).is_file():
        raise HTTPException(404, "فایل بسته در مخزن موجود نیست؛ بازیابی پشتیبان لازم است")
    return FileResponse(batch.archive_path, media_type="application/zip", filename=f"{batch.batch_number}.zip",
                        headers={"X-Export-Batch-Id": batch.id, "X-Export-Batch-Number": batch.batch_number,
                                 "X-Export-SHA256": batch.archive_sha256 or ""})


@router.get("/transfer/batches")
def list_transfer_batches(db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    """Acknowledged accounting-inbox batches that the accountant or operations manager can send to the desktop."""
    stmt = select(ExportBatch).where(ExportBatch.status == "ACKNOWLEDGED")
    if user.role == "ACCOUNTING":
        stmt = stmt.where(ExportBatch.recipient_id == user.id)
    batches = db.scalars(stmt.order_by(ExportBatch.acknowledged_at.desc()).limit(200)).all()
    return _batch_summaries(db, batches)


@router.post("/transfer/batches/send")
def send_transfer_batches(data: TransferSendIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*BANK_ROLES))):
    """Mark acknowledged batches as delivered to the desktop; resending needs the operations manager."""
    if data.resend and user.role != "OPERATIONS_MANAGER":
        raise HTTPException(403, "ارسال مجدد بسته فقط با مجوز مدیر عملیات مجاز است")
    ids = list(dict.fromkeys(data.batch_ids))
    batches = db.scalars(select(ExportBatch).where(ExportBatch.id.in_(ids)).with_for_update()).all()
    if len(batches) != len(ids) or (user.role == "ACCOUNTING" and any(b.recipient_id != user.id for b in batches)):
        raise HTTPException(404, "بسته ارسال یافت نشد")
    not_acknowledged = [b.batch_number for b in batches if b.status != "ACKNOWLEDGED"]
    if not_acknowledged:
        raise HTTPException(409, f"فقط بسته‌های تأییدشده صندوق حسابداری قابل ارسال هستند: {'، '.join(not_acknowledged)}")
    already = [b.batch_number for b in batches if b.transferred_at]
    if already and not data.resend:
        raise HTTPException(409, f"این بسته قبلاً تحویل رایانه شده است؛ برای ارسال مجدد از مدیر عملیات استفاده کنید: {'، '.join(already)}")
    now = utcnow()
    for batch in batches:
        old = {"transferred_at": batch.transferred_at, "transferred_by": batch.transferred_by,
               "pc_acknowledged_at": batch.pc_acknowledged_at, "pc_acknowledged_by": batch.pc_acknowledged_by}
        batch.transferred_at = now; batch.transferred_by = user.id
        batch.pc_acknowledged_at = None; batch.pc_acknowledged_by = None
        log_action(db, user.id, "RESEND_TO_PC" if data.resend else "SEND_TO_PC", "ExportBatch", batch.id,
                   old, {"transferred_by": user.id, "resent": data.resend})
    # Lock every case of these batches on the case row itself.
    case_ids = db.scalars(select(ExportBatchItem.truck_case_id)
                          .where(ExportBatchItem.export_batch_id.in_([b.id for b in batches]))).all()
    for case in db.scalars(select(TruckCase).where(TruckCase.id.in_(case_ids))).all():
        case.sent_to_pc = True
    db.commit()
    return _batch_summaries(db, batches)


@router.post("/transfer/batches/acknowledge")
def acknowledge_transfer_batches(data: TransferAckIn, db: Session = Depends(get_db),
                                 user: User = Depends(require_roles("ADMIN", "OPERATIONS_MANAGER"))):
    ids = list(dict.fromkeys(data.batch_ids))
    batches = db.scalars(select(ExportBatch).where(ExportBatch.id.in_(ids))).all()
    if len(batches) != len(ids):
        raise HTTPException(404, "بسته ارسال یافت نشد")
    not_sent = [b.batch_number for b in batches if not b.transferred_at]
    if not_sent:
        raise HTTPException(409, f"این بسته‌ها هنوز به رایانه ارسال نشده‌اند: {'، '.join(not_sent)}")
    now = utcnow()
    for batch in batches:
        if batch.pc_acknowledged_at:
            continue
        batch.pc_acknowledged_at = now; batch.pc_acknowledged_by = user.id
        log_action(db, user.id, "PC_ACK", "ExportBatch", batch.id, new_value={"acknowledged_by": user.id})
    db.commit()
    return _batch_summaries(db, batches)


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
        db.add(BankLine(id=str(uuid4()), bank_account=title, occurred_at=stored_local(now), truck_case_id=cid,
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
    batch.status = "ACKNOWLEDGED"; batch.acknowledged_at = now; batch.acknowledged_by = user.id; batch.notes = data.notes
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
                          user: User = Depends(require_roles("ACCOUNTING", "ADMIN", "OPERATIONS_MANAGER"))):
    case = db.get(TruckCase, case_id)
    if not case:
        raise HTTPException(404, "پرونده یافت نشد")
    ensure_sent_case_editable(user, case)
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
                           user: User = Depends(require_roles("ACCOUNTING", "ADMIN", "OPERATIONS_MANAGER"))):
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
    files = []
    for a in attachments:
        path = attachment_file_path(db, case, a.stored_name)
        if path is not None:
            files.append(path)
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
    ensure_sent_case_editable(user, case)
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
        # The admin approves the request; this is the defined deletion path for a sent case.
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
    validate_report_range(from_date, to_date)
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
              limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
              page: int | None = Query(default=None, ge=1), page_size: int | None = Query(default=None, ge=1, le=200),
              db: Session = Depends(get_db), user: User = Depends(require_roles(*MANAGER_ROLES))):
    paged, resolved_page, resolved_size, resolved_offset = page_window(page, page_size, limit, offset)
    stmt = _audit_query(entity_type, entity_id, action, from_date, to_date)
    names = {u.id: (u.username, u.full_name) for u in db.scalars(select(User)).all()}
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc())
                      .offset(resolved_offset).limit(resolved_size)).all()
    items = [{"id": a.id, "user_id": a.user_id, "username": names.get(a.user_id, (None, None))[0],
              "full_name": names.get(a.user_id, (None, None))[1], "action": a.action, "entity_type": a.entity_type,
              "entity_id": a.entity_id, "old_value": a.old_value, "new_value": a.new_value,
              "created_at": a.created_at, "date_jalali": jalali_date(a.created_at), "time": local_time(a.created_at),
              "device_id": a.device_id} for a in rows]
    if not paged:
        return items
    total = db.scalar(stmt.with_only_columns(func.count(AuditLog.id)).order_by(None)) or 0
    return page_result(items, total, resolved_page, resolved_size)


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
    report_limit = report_max_rows()
    if report_limit:
        stmt = stmt.limit(report_limit + 1)
    audit_rows = db.scalars(stmt.order_by(AuditLog.created_at.asc())).all()
    enforce_report_limit(len(audit_rows), "ردیف لاگ")
    names = {u.id: (u.username, u.full_name) for u in db.scalars(select(User)).all()}
    records = [{"id": a.id, "created_at": a.created_at.isoformat(), "user_id": a.user_id,
                "username": names.get(a.user_id, (None, None))[0], "full_name": names.get(a.user_id, (None, None))[1],
                "action": a.action, "entity_type": a.entity_type, "entity_id": a.entity_id,
                "old_value": a.old_value, "new_value": a.new_value, "device_id": a.device_id}
               for a in audit_rows]
    stamp = file_stamp()
    if export_format == "json":
        path = _temp_report_path(".json")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(records, handle, ensure_ascii=False, indent=1)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        name, media = f"Gomrok-Audit-{stamp}.json", "application/json"
    else:
        path = _temp_report_path(".csv")
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write("\ufeff")
                writer = csv.writer(handle)
                writer.writerow(["زمان", "کاربر", "نام کامل", "رویداد", "بخش", "شناسه رکورد",
                                 "مقدار قبلی", "مقدار جدید", "دستگاه", "شناسه لاگ"])
                for r in records:
                    writer.writerow([safe_csv_cell(r["created_at"]), safe_csv_cell(r["username"] or ""),
                                     safe_csv_cell(r["full_name"] or ""), safe_csv_cell(r["action"]),
                                     safe_csv_cell(r["entity_type"]), safe_csv_cell(r["entity_id"]),
                                     safe_csv_cell(r["old_value"] or ""), safe_csv_cell(r["new_value"] or ""),
                                     safe_csv_cell(r["device_id"] or ""), safe_csv_cell(r["id"])])
        except Exception:
            path.unlink(missing_ok=True)
            raise
        name, media = f"Gomrok-Audit-{stamp}.csv", "text/csv; charset=utf-8"
    try:
        log_action(db, user.id, "EXPORT_AUDIT", "AuditLog", "export", new_value={
            "file": name, "format": export_format, "rows": len(records),
            "from": from_date.isoformat() if from_date else None, "to": to_date.isoformat() if to_date else None})
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return _stream_file_response(path, media, name)
