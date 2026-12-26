"""Admin API for independent systems/organizations and their user memberships."""
from __future__ import annotations

import logging
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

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
    """Only the admin of the default system manages the list of systems."""
    single_user.forbid_in_single_user()
    if getattr(request.state, "system_id", tenancy.DEFAULT_SYSTEM_ID) != tenancy.DEFAULT_SYSTEM_ID:
        raise HTTPException(403, "مدیریت سیستم‌ها فقط از سیستم اصلی مجاز است")
    return user


def _account_dict(user: User) -> dict:
    return {"id": user.id, "user_code": user.user_code, "username": user.username, "full_name": user.full_name,
            "mobile": user.mobile, "role": user.role, "is_active": user.is_active,
            "allowed_modules": user.allowed_modules, "password_hash": user.password_hash}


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


def _next_user_code(db: Session) -> str:
    codes = db.scalars(select(User.user_code).where(User.user_code.is_not(None))).all()
    numbers = [int(code[2:]) for code in codes if code and code.startswith("U-") and code[2:].isdigit()]
    return f"U-{(max(numbers) + 1 if numbers else 1):04d}"


def _upsert_membership(db: Session, system_id: str, user: User, role: str | None = None) -> SystemMembership:
    username = user.username.strip().lower()
    item = db.scalar(select(SystemMembership).where(
        SystemMembership.system_id == system_id, SystemMembership.user_id == user.id))
    duplicate = db.scalar(select(SystemMembership).where(
        SystemMembership.system_id == system_id, SystemMembership.username == username,
        SystemMembership.user_id != user.id))
    if duplicate is not None:
        raise HTTPException(409, "این نام کاربری قبلاً در همین سیستم به کاربر دیگری تخصیص یافته است")
    if item is None:
        item = SystemMembership(id=str(uuid4()), system_id=system_id, user_id=user.id, username=username,
                                full_name=user.full_name, role=role or user.role, is_active=True)
        db.add(item)
    else:
        item.username = username
        item.full_name = user.full_name
        item.role = role or user.role
        item.is_active = bool(user.is_active)
        item.updated_at = utcnow()
    return item


def _audit(db: Session, actor: User, action: str, entity_id: str, old_value=None, new_value=None) -> None:
    log_action(db, actor.id, action, "System", entity_id, old_value, new_value)


def _revoke_sessions(db: Session, user_id: str) -> None:
    now = utcnow()
    for session in db.scalars(select(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None))).all():
        session.revoked_at = now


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

    if data.admin_user_id:
        source = ctrl.get(User, data.admin_user_id)
        if source is None:
            raise HTTPException(404, "کاربر مدیر انتخاب‌شده یافت نشد")
        if not source.is_active:
            raise HTTPException(409, "کاربر مدیر انتخاب‌شده غیرفعال است")
        admin_spec = _account_dict(source)
    elif data.admin_username:
        username = _normalize_username(data.admin_username)
        if not data.admin_password:
            raise HTTPException(422, "رمز عبور مدیر جدید را وارد کنید")
        full_name = (data.admin_full_name or "").strip()
        if len(full_name) < 2:
            raise HTTPException(422, "نام کامل مدیر جدید را وارد کنید")
        admin_spec = {"id": str(uuid4()), "username": username, "password_hash": hash_password(data.admin_password),
                      "full_name": full_name, "mobile": None, "allowed_modules": None}
    else:
        source = ctrl.get(User, actor.id)
        if source is None:
            raise HTTPException(409, "حساب مدیر فعلی پیدا نشد")
        admin_spec = _account_dict(source)
    admin_spec["full_name"] = admin_spec.get("full_name") or admin_spec["username"]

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


def _assign_default_member(ctrl: Session, actor: User, target: AppSystem, data: SystemMemberIn) -> SystemMembership:
    username = _normalize_username(data.username) if data.username else None
    source = ctrl.get(User, data.user_id) if data.user_id else None
    if data.user_id and source is None:
        raise HTTPException(404, "کاربر انتخاب‌شده یافت نشد")
    if source is None and username:
        source = ctrl.scalar(select(User).where(func.lower(User.username) == username))
    if source is None:
        if not username or not data.password:
            raise HTTPException(422, "کاربر موجود را انتخاب کنید یا نام کاربری و رمز عبور کاربر جدید را وارد کنید")
        if not data.full_name or len(data.full_name.strip()) < 2:
            raise HTTPException(422, "نام کامل کاربر جدید را وارد کنید")
        role = _role(data.role)
        source = User(id=str(uuid4()), username=username, password_hash=hash_password(data.password),
                      full_name=data.full_name.strip(), role=role, is_active=True,
                      user_code=_next_user_code(ctrl), allowed_modules=None)
        ctrl.add(source)
        ctrl.flush()
    else:
        role = _role(data.role, source.role)
        changed_sessions = False
        if data.full_name and data.full_name.strip() != source.full_name:
            source.full_name = data.full_name.strip()
        if role != source.role:
            if source.role == "ADMIN" and source.is_active:
                admins = ctrl.scalar(select(func.count()).select_from(User).where(
                    User.role == "ADMIN", User.is_active.is_(True))) or 0
                if admins <= 1:
                    raise HTTPException(409, "حداقل یک مدیر فعال باید در سامانه باقی بماند")
            source.role = role
            changed_sessions = True
        if data.password:
            if len(data.password) < 1:
                raise HTTPException(422, "رمز عبور نمی‌تواند خالی باشد")
            source.password_hash = hash_password(data.password)
            changed_sessions = True
        source.is_active = True
        if changed_sessions:
            _revoke_sessions(ctrl, source.id)
    item = _upsert_membership(ctrl, target.id, source, data.role or source.role)
    _audit(ctrl, actor, "ASSIGN_SYSTEM_MEMBER", target.id, new_value=_member_dict(item))
    ctrl.commit()
    ctrl.refresh(item)
    return item


def _assign_tenant_member(ctrl: Session, actor: User, target: AppSystem, data: SystemMemberIn) -> SystemMembership:
    source = ctrl.get(User, data.user_id) if data.user_id else None
    if data.user_id and source is None:
        raise HTTPException(404, "کاربر انتخاب‌شده در سیستم اصلی یافت نشد")
    username = _normalize_username(data.username) if data.username else None
    if source is None and username:
        source = ctrl.scalar(select(User).where(func.lower(User.username) == username))
    if source is None and not username:
        raise HTTPException(422, "کاربر موجود را انتخاب کنید یا مشخصات کاربر جدید را وارد کنید")

    factory = tenancy.session_factory_for_system_id(target.id)
    with factory() as tenant_db:
        snapshot = None
        if source is not None:
            existing = tenant_db.get(User, source.id)
            if existing is None:
                by_name = tenant_db.scalar(select(User).where(func.lower(User.username) == source.username.lower()))
                if by_name is not None and by_name.id != source.id:
                    raise HTTPException(409, "این نام کاربری در سیستم مقصد به حساب دیگری تعلق دارد")
                existing = by_name
            role = _role(data.role, source.role)
            password_hash = hash_password(data.password) if data.password else source.password_hash
            full_name = (data.full_name or source.full_name).strip()
            if existing is None:
                user_code = source.user_code
                if user_code and tenant_db.scalar(select(User.id).where(User.user_code == user_code)):
                    user_code = _next_user_code(tenant_db)
                existing = User(id=source.id, username=source.username, password_hash=password_hash,
                                full_name=full_name, mobile=source.mobile, role=role, is_active=True,
                                user_code=user_code or _next_user_code(tenant_db),
                                allowed_modules=source.allowed_modules)
                tenant_db.add(existing)
            else:
                revoke = bool(data.password) or existing.role != role or not existing.is_active
                existing.username = source.username
                existing.password_hash = password_hash
                existing.full_name = full_name
                existing.mobile = source.mobile
                existing.role = role
                existing.is_active = True
                if revoke:
                    _revoke_sessions(tenant_db, existing.id)
            tenant_db.flush()
            snapshot = existing
        else:
            assert username is not None
            existing = tenant_db.scalar(select(User).where(func.lower(User.username) == username))
            if existing is None:
                if not data.password:
                    raise HTTPException(422, "برای کاربر جدید رمز عبور را وارد کنید")
                if not data.full_name or len(data.full_name.strip()) < 2:
                    raise HTTPException(422, "نام کامل کاربر جدید را وارد کنید")
                existing = User(id=str(uuid4()), username=username, password_hash=hash_password(data.password),
                                full_name=data.full_name.strip(), role=_role(data.role), is_active=True,
                                user_code=_next_user_code(tenant_db), allowed_modules=None)
                tenant_db.add(existing)
            else:
                role = _role(data.role, existing.role)
                revoke = bool(data.password) or existing.role != role or not existing.is_active
                existing.role = role
                if data.password:
                    existing.password_hash = hash_password(data.password)
                if data.full_name:
                    existing.full_name = data.full_name.strip()
                existing.is_active = True
                if revoke:
                    _revoke_sessions(tenant_db, existing.id)
            tenant_db.flush()
            snapshot = existing
        tenant_db.commit()
        tenant_db.refresh(snapshot)
        item = _upsert_membership(ctrl, target.id, snapshot, data.role or snapshot.role)
        _audit(ctrl, actor, "ASSIGN_SYSTEM_MEMBER", target.id, new_value=_member_dict(item))
        ctrl.commit()
        ctrl.refresh(item)
        return item


@router.post("/systems/{system_id}/members", status_code=201)
def assign_system_member(system_id: str, data: SystemMemberIn, ctrl: Session = Depends(get_control_db),
                         actor: User = Depends(platform_admin)):
    target = ctrl.get(AppSystem, system_id)
    if target is None:
        raise HTTPException(404, "سیستم یافت نشد")
    if target.is_default or target.id == tenancy.DEFAULT_SYSTEM_ID:
        return _member_dict(_assign_default_member(ctrl, actor, target, data))
    return _member_dict(_assign_tenant_member(ctrl, actor, target, data))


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

    if target.is_default or target.id == tenancy.DEFAULT_SYSTEM_ID:
        user = ctrl.get(User, user_id)
        if user is None:
            raise HTTPException(404, "کاربر یافت نشد")
        if user.role == "ADMIN" and user.is_active:
            admins = ctrl.scalar(select(func.count()).select_from(User).where(
                User.role == "ADMIN", User.is_active.is_(True))) or 0
            if admins <= 1:
                raise HTTPException(409, "حداقل یک مدیر فعال باید در سامانه باقی بماند")
        user.is_active = False
        _revoke_sessions(ctrl, user.id)
        ctrl.delete(membership)
        _audit(ctrl, actor, "REMOVE_SYSTEM_MEMBER", target.id, old_value=old, new_value={"removed": True})
        ctrl.commit()
        return {"removed": True, "user_id": user_id}

    factory = tenancy.session_factory_for_system_id(target.id)
    with factory() as tenant_db:
        user = tenant_db.get(User, user_id)
        if user is not None:
            if user.role == "ADMIN" and user.is_active:
                admins = tenant_db.scalar(select(func.count()).select_from(User).where(
                    User.role == "ADMIN", User.is_active.is_(True))) or 0
                if admins <= 1:
                    raise HTTPException(409, "حداقل یک مدیر فعال باید در این سیستم باقی بماند")
            user.is_active = False
            _revoke_sessions(tenant_db, user.id)
            tenant_db.commit()
    ctrl.delete(membership)
    _audit(ctrl, actor, "REMOVE_SYSTEM_MEMBER", target.id, old_value=old, new_value={"removed": True})
    ctrl.commit()
    return {"removed": True, "user_id": user_id}
