"""Admin API for independent systems/organizations and their own user accounts.

Every user belongs to exactly one system. Creating an account in another system always creates a new,
separate account; no user row is copied between systems and usernames are globally unique.
"""
from __future__ import annotations

import logging
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.router import next_user_code
from app.core.security import hash_password, require_roles
from app.db.session import SessionLocal
from app.models import AppSystem, SystemMembership, User, UserSession, utcnow
from app.schemas import SystemCreateIn, SystemMemberIn, SystemUpdateIn
from app.services import single_user, tenancy
from app.services.audit import log_action

router = APIRouter()
log = logging.getLogger("gomrok")
_USERNAME_RE = re.compile(r"^[a-z0-9_-]{3,80}$")


def get_control_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def platform_admin(request: Request, user: User = Depends(require_roles("ADMIN"))) -> User:
    """Only the admin of the default system manages the list of systems and their first accounts."""
    single_user.forbid_in_single_user()
    if getattr(request.state, "system_id", tenancy.DEFAULT_SYSTEM_ID) != tenancy.DEFAULT_SYSTEM_ID:
        raise HTTPException(403, "مدیریت سیستم‌ها فقط از سیستم اصلی مجاز است")
    return user


def _member_dict(item: SystemMembership) -> dict:
    return {"id": item.id, "system_id": item.system_id, "user_id": item.user_id, "username": item.username,
            "full_name": item.full_name, "role": item.role, "is_active": item.is_active,
            "created_at": item.created_at, "updated_at": item.updated_at}


def _summary(row: AppSystem, member_count: int = 0) -> dict:
    return {"id": row.id, "slug": row.slug, "name": row.name, "is_active": row.is_active,
            "is_default": row.is_default, "database_type": row.database_url.split(":", 1)[0],
            "member_count": member_count, "created_at": row.created_at, "updated_at": row.updated_at}


def _normalize_username(value: str | None) -> str:
    username = (value or "").strip().lower()
    if not _USERNAME_RE.fullmatch(username):
        raise HTTPException(422, "نام کاربری باید ۳ تا ۸۰ نویسه شامل حروف کوچک انگلیسی، عدد، خط تیره یا زیرخط باشد")
    return username


def _role(value: str | None, fallback: str = "RECORDER") -> str:
    role = (value or fallback).strip().upper()
    if role not in tenancy.SYSTEM_ROLES:
        raise HTTPException(422, "نقش کاربر نامعتبر است")
    return role


def _audit(db: Session, actor: User, action: str, entity_id: str, old_value=None, new_value=None) -> None:
    log_action(db, actor.id, action, "System", entity_id, old_value, new_value)


def _revoke_sessions(db: Session, user_id: str) -> None:
    now = utcnow()
    for session in db.scalars(select(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None))).all():
        session.revoked_at = now


def _require_username_free(username: str, system_id: str | None) -> None:
    if tenancy.username_used_by_other_system(username, system_id):
        raise HTTPException(409, "این نام کاربری در سیستم دیگری ثبت شده است؛ هر کاربر فقط به یک سیستم تعلق دارد")


def _is_default_system(target: AppSystem) -> bool:
    return bool(target.is_default or target.id == tenancy.DEFAULT_SYSTEM_ID)


def _save_user_account(db: Session, username: str, password: str | None, full_name: str,
                       role_override: str | None) -> User:
    """Create or update an account in the database that stores the target system's users."""
    user = db.scalar(select(User).where(func.lower(User.username) == username))
    if user is None:
        if not password:
            raise HTTPException(422, "برای کاربر جدید رمز عبور را وارد کنید")
        if len(full_name) < 2:
            raise HTTPException(422, "نام کامل کاربر جدید را وارد کنید")
        password_hash = hash_password(password)
        # The unique index on user_code guards the next-code read; retry a few times under concurrent requests.
        for attempt in range(4):
            user = User(id=str(uuid4()), username=username, password_hash=password_hash,
                        full_name=full_name, role=role_override or "RECORDER", is_active=True,
                        user_code=next_user_code(db), allowed_modules=None)
            db.add(user)
            try:
                db.flush()
                return user
            except IntegrityError as exc:
                db.rollback()
                if db.scalar(select(User.id).where(func.lower(User.username) == username)) is not None:
                    raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است") from exc
                if attempt == 3:
                    raise HTTPException(409, "کد کاربر هم‌زمان تخصیص یافت؛ دوباره تلاش کنید") from exc
                # Another request took this user code; re-read the highest code and retry.
        raise HTTPException(409, "کد کاربر هم‌زمان تخصیص یافت؛ دوباره تلاش کنید")
    new_role = role_override or user.role
    if user.role == "ADMIN" and user.is_active and new_role != "ADMIN":
        admins = db.scalar(select(func.count()).select_from(User).where(
            User.role == "ADMIN", User.is_active.is_(True))) or 0
        if admins <= 1:
            raise HTTPException(409, "حداقل یک مدیر فعال باید در این سیستم باقی بماند")
    revoked = False
    if full_name:
        if len(full_name) < 2:
            raise HTTPException(422, "نام کامل کاربر نباید کوتاه باشد")
        user.full_name = full_name
    if new_role != user.role:
        user.role = new_role
        revoked = True
    if password:
        user.password_hash = hash_password(password)
        revoked = True
    if not user.is_active:
        user.is_active = True
        revoked = True
    if revoked:
        _revoke_sessions(db, user.id)
    return user


def _deactivate_user_account(db: Session, user: User | None, *, require_existing: bool = False) -> None:
    if user is None:
        if require_existing:
            raise HTTPException(404, "کاربر یافت نشد")
        return
    if user.role == "ADMIN" and user.is_active:
        admins = db.scalar(select(func.count()).select_from(User).where(
            User.role == "ADMIN", User.is_active.is_(True))) or 0
        if admins <= 1:
            raise HTTPException(409, "حداقل یک مدیر فعال باید در این سیستم باقی بماند")
    user.is_active = False
    _revoke_sessions(db, user.id)


@router.get("/auth/systems")
def public_systems():
    """Public list of active systems shown on the login screen."""
    with SessionLocal() as db:
        rows = db.scalars(select(AppSystem).where(AppSystem.is_active.is_(True))
                          .order_by(AppSystem.is_default.desc(), AppSystem.name)).all()
        if not rows:
            return [tenancy.public_system_info(tenancy.default_system_info())]
        return [tenancy.public_system_info(tenancy.system_info_from_row(row)) for row in rows]


@router.get("/systems")
def list_systems(ctrl: Session = Depends(get_control_db), actor: User = Depends(platform_admin)):
    rows = ctrl.scalars(select(AppSystem).order_by(AppSystem.is_default.desc(), AppSystem.created_at)).all()
    counts = dict(ctrl.execute(select(SystemMembership.system_id, func.count())
                               .where(SystemMembership.is_active.is_(True))
                               .group_by(SystemMembership.system_id)).all())
    return [_summary(row, int(counts.get(row.id, 0))) for row in rows]


@router.post("/systems", status_code=201)
def create_system(data: SystemCreateIn, ctrl: Session = Depends(get_control_db),
                  actor: User = Depends(platform_admin)):
    name = (data.name or "").strip()
    if len(name) < 2:
        raise HTTPException(422, "نام سیستم را وارد کنید")
    slug = tenancy.validate_system_slug(data.slug, name)
    if tenancy.system_exists_by_slug(ctrl, slug):
        raise HTTPException(409, "این شناسه سیستم قبلاً استفاده شده است")
    if not data.admin_username:
        raise HTTPException(422, "نام کاربری مدیر سیستم جدید را وارد کنید")
    if not data.admin_password:
        raise HTTPException(422, "رمز عبور مدیر سیستم جدید را وارد کنید")
    admin_username = _normalize_username(data.admin_username)
    admin_full_name = (data.admin_full_name or "").strip()
    if len(admin_full_name) < 2:
        raise HTTPException(422, "نام کامل مدیر سیستم جدید را وارد کنید")
    if not data.admin_password.strip():
        raise HTTPException(422, "رمز عبور نمی‌تواند خالی باشد")
    _require_username_free(admin_username, None)

    admin_spec = {"id": str(uuid4()), "username": admin_username,
                  "password_hash": hash_password(data.admin_password), "full_name": admin_full_name,
                  "mobile": None, "allowed_modules": None}
    database_url = tenancy.target_database_url(slug)
    try:
        tenancy.initialize_tenant_database(database_url, admin_spec)
    except Exception as exc:  # noqa: BLE001
        log.exception("creating database for system %s failed", slug)
        tenancy.cleanup_new_database(database_url)
        raise HTTPException(500, "ایجاد پایگاه داده سیستم جدید انجام نشد") from exc

    row = AppSystem(id=str(uuid4()), slug=slug, name=name, database_url=database_url,
                    is_active=True, is_default=False)
    ctrl.add(row)
    try:
        ctrl.flush()
        membership = SystemMembership(id=str(uuid4()), system_id=row.id, user_id=admin_spec["id"],
                                      username=admin_spec["username"], full_name=admin_spec["full_name"],
                                      role="ADMIN", is_active=True)
        ctrl.add(membership)
        summary = _summary(row, 1)
        _audit(ctrl, actor, "CREATE_SYSTEM", row.id, new_value=summary)
        ctrl.commit()
    except IntegrityError as exc:
        ctrl.rollback()
        tenancy.cleanup_new_database(database_url)
        raise HTTPException(409, "ثبت سیستم به علت تعارض انجام نشد") from exc
    except Exception:
        ctrl.rollback()
        tenancy.evict_system_cache(row.id)
        tenancy.cleanup_new_database(database_url)
        raise
    tenancy.ensure_system_storage(slug)
    return summary


@router.patch("/systems/{system_id}")
def update_system(system_id: str, data: SystemUpdateIn, ctrl: Session = Depends(get_control_db),
                  actor: User = Depends(platform_admin)):
    row = ctrl.get(AppSystem, system_id)
    if row is None:
        raise HTTPException(404, "سیستم یافت نشد")
    old = _summary(row)
    if data.name is not None:
        if len(data.name.strip()) < 2:
            raise HTTPException(422, "نام سیستم را وارد کنید")
        row.name = data.name.strip()
    if data.is_active is not None and data.is_active != row.is_active:
        if row.is_default and not data.is_active:
            raise HTTPException(409, "سیستم اصلی را نمی‌توان غیرفعال کرد")
        row.is_active = data.is_active
        if not row.is_active:
            tenancy.evict_system_cache(row.id)
    row.updated_at = utcnow()
    _audit(ctrl, actor, "UPDATE_SYSTEM", row.id, old, _summary(row))
    ctrl.commit()
    ctrl.refresh(row)
    counts = ctrl.scalar(select(func.count()).select_from(SystemMembership).where(
        SystemMembership.system_id == row.id, SystemMembership.is_active.is_(True))) or 0
    return _summary(row, int(counts))


@router.get("/systems/{system_id}/members")
def list_system_members(system_id: str, ctrl: Session = Depends(get_control_db),
                        actor: User = Depends(platform_admin)):
    row = ctrl.get(AppSystem, system_id)
    if row is None:
        raise HTTPException(404, "سیستم یافت نشد")
    items = ctrl.scalars(select(SystemMembership).where(SystemMembership.system_id == system_id)
                         .order_by(SystemMembership.role, SystemMembership.username)).all()
    return [_member_dict(item) for item in items]


def _save_member_user(ctrl: Session, target: AppSystem, actor: User, data: SystemMemberIn) -> SystemMembership:
    if not data.username:
        raise HTTPException(422, "نام کاربری را وارد کنید")
    username = _normalize_username(data.username)
    _require_username_free(username, target.id)
    role_override = _role(data.role) if data.role else None
    password = data.password
    if password is not None and not password.strip():
        raise HTTPException(422, "رمز عبور نمی‌تواند خالی باشد")
    full_name = (data.full_name or "").strip()

    if _is_default_system(target):
        # Default users and memberships share the control database transaction.
        try:
            user = _save_user_account(ctrl, username, password, full_name, role_override)
            membership = tenancy.upsert_membership(ctrl, target.id, user, role_override or user.role)
            _audit(ctrl, actor, "SAVE_SYSTEM_MEMBER", target.id, new_value=_member_dict(membership))
            ctrl.commit()
        except HTTPException:
            ctrl.rollback()
            raise
        except IntegrityError as exc:
            ctrl.rollback()
            raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است") from exc
        except Exception:
            ctrl.rollback()
            raise
        ctrl.refresh(membership)
        return membership

    # Tenant database is separate: claim the username in the control database before committing
    # the local account. A losing concurrent request rolls back its uncommitted tenant user.
    factory = tenancy.session_factory_for_system_id(target.id)
    try:
        with factory() as tenant_db:
            user = _save_user_account(tenant_db, username, password, full_name, role_override)
            # Claim before committing the local account, including reactivating an existing local row.
            with tenancy.claimed_membership(target.id, user, role=role_override or user.role):
                tenant_db.commit()
            tenant_db.refresh(user)
    except HTTPException:
        raise
    except IntegrityError as exc:
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است") from exc

    try:
        membership = tenancy.upsert_membership(ctrl, target.id, user, role_override or user.role)
        _audit(ctrl, actor, "SAVE_SYSTEM_MEMBER", target.id, new_value=_member_dict(membership))
        ctrl.commit()
    except HTTPException:
        ctrl.rollback()
        raise
    except IntegrityError as exc:
        ctrl.rollback()
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است") from exc
    except Exception:
        ctrl.rollback()
        raise
    ctrl.refresh(membership)
    return membership


@router.post("/systems/{system_id}/members", status_code=201)
def save_system_member(system_id: str, data: SystemMemberIn, ctrl: Session = Depends(get_control_db),
                       actor: User = Depends(platform_admin)):
    target = ctrl.get(AppSystem, system_id)
    if target is None:
        raise HTTPException(404, "سیستم یافت نشد")
    return _member_dict(_save_member_user(ctrl, target, actor, data))


@router.delete("/systems/{system_id}/members/{user_id}")
def remove_system_member(system_id: str, user_id: str, ctrl: Session = Depends(get_control_db),
                         actor: User = Depends(platform_admin)):
    target = ctrl.get(AppSystem, system_id)
    if target is None:
        raise HTTPException(404, "سیستم یافت نشد")
    membership = ctrl.scalar(select(SystemMembership).where(
        SystemMembership.system_id == system_id, SystemMembership.user_id == user_id))
    if membership is None:
        raise HTTPException(404, "عضویت کاربر یافت نشد")
    old = _member_dict(membership)

    if _is_default_system(target):
        _deactivate_user_account(ctrl, ctrl.get(User, user_id), require_existing=True)
        ctrl.delete(membership)
        _audit(ctrl, actor, "REMOVE_SYSTEM_MEMBER", target.id, old_value=old, new_value={"removed": True})
        ctrl.commit()
        return {"removed": True, "user_id": user_id}

    factory = tenancy.session_factory_for_system_id(target.id)
    with factory() as tenant_db:
        _deactivate_user_account(tenant_db, tenant_db.get(User, user_id))
        tenant_db.commit()
    ctrl.delete(membership)
    _audit(ctrl, actor, "REMOVE_SYSTEM_MEMBER", target.id, old_value=old, new_value={"removed": True})
    ctrl.commit()
    return {"removed": True, "user_id": user_id}
