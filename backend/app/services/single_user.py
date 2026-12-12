"""Single-user edition helpers: who the owner is, the optional app lock, and the public mode summary.

In this edition one person does the work of every role (recorder, yard user, operations manager,
accountant, admin). The owner is the bootstrap ADMIN account; ADMIN already passes every role check,
so no permission rules change. What changes is everything that needed a *second* person: the owner
is signed in automatically, can send accounting batches to themself, and can delete a trailer
directly instead of filing a request they would then approve.
"""
from __future__ import annotations

import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import AppSetting, User, utcnow

SETTING_KEY = "single_user"
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"}
# The case list loads from the database on every change (no local copy, no sync). Unfinished trailers are
# always included; finished ones (exported/closed) are capped so the list stays quick for years of use.
FINISHED_CASES_IN_LIST = 1500
UNFINISHED_STATUSES = ("OPEN", "IN_PROGRESS", "READY_FOR_ACCOUNTING")


def is_loopback(host: str | None) -> bool:
    return (host or "").strip().lower() in LOOPBACK_HOSTS


def require_single_user() -> None:
    if not settings.single_user_mode:
        raise HTTPException(404, "این قابلیت فقط در نسخه تک‌کاربره وجود دارد")


def forbid_in_single_user() -> None:
    if settings.single_user_mode:
        raise HTTPException(409, "در نسخه تک‌کاربره مدیریت کاربران وجود ندارد؛ همه کارها با حساب مالک انجام می‌شود")


def get_owner(db: Session) -> User | None:
    """The bootstrap admin when it is active, otherwise the oldest active ADMIN (e.g. a copied legacy database)."""
    name = settings.bootstrap_admin_username.strip().lower()
    owner = db.scalar(select(User).where(User.username == name, User.role == "ADMIN", User.is_active.is_(True)))
    if owner:
        return owner
    return db.scalar(select(User).where(User.role == "ADMIN", User.is_active.is_(True)).order_by(User.created_at))


def _read(db: Session) -> dict:
    row = db.get(AppSetting, SETTING_KEY)
    try:
        value = json.loads(row.value) if row else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def lock_enabled(db: Session) -> bool:
    # On by default: every start asks for the owner's password. The app lock row is only written when the
    # owner switches it off (or back on), so installations without a row are locked too.
    return bool(_read(db).get("lock", True))


def set_lock(db: Session, enabled: bool) -> None:
    text = json.dumps({**_read(db), "lock": bool(enabled)}, ensure_ascii=False)
    row = db.get(AppSetting, SETTING_KEY)
    if row:
        row.value = text
        row.updated_at = utcnow()
    else:
        db.add(AppSetting(key=SETTING_KEY, value=text, updated_at=utcnow()))


def mode_summary(db: Session) -> dict:
    """Public, non-sensitive description the login screen needs before anybody is signed in."""
    if not settings.single_user_mode:
        return {"edition": "multi", "single_user": False, "auto_login": False, "lock_enabled": False,
                "owner_username": None, "owner_name": None, "app_version": settings.app_version}
    owner = get_owner(db)
    locked = lock_enabled(db)
    return {"edition": "single", "single_user": True, "auto_login": not locked, "lock_enabled": locked,
            "owner_username": owner.username if owner else None, "owner_name": owner.full_name if owner else None,
            "app_version": settings.app_version}
