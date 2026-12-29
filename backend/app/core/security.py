from datetime import datetime, timedelta, timezone
import hashlib
import secrets

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models import User, UserSession
from app.services.tenancy import DEFAULT_SYSTEM_ID

_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
bearer = HTTPBearer(auto_error=False)


def hash_password(password: str, enforce_policy: bool = True) -> str:
    # Any non-empty password is accepted (owner requirement). `enforce_policy` stays in the signature for
    # the bootstrap/reset callers, but no length or character rule is applied anywhere.
    if not enforce_policy:
        if not password:
            raise ValueError("رمز عبور خالی است")
        return _hasher.hash(password)
    if not password:
        raise ValueError("رمز عبور خالی است")
    return _hasher.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    try:
        return _hasher.verify(encoded, password)
    except (VerifyMismatchError, VerificationError, ValueError):
        return False


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def refresh_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(user: User, session_id: str, system_id: str | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.id,
        "sid": session_id,
        "sys": system_id or DEFAULT_SYSTEM_ID,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
        "typ": "access",
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="احراز هویت لازم است", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        if payload.get("typ") != "access" or not payload.get("sub") or not payload.get("sid"):
            raise ValueError("invalid token")
        expected_system = getattr(request.state, "system_id", DEFAULT_SYSTEM_ID)
        if payload.get("sys") != expected_system:
            raise ValueError("wrong system")
    except Exception:
        raise HTTPException(status_code=401, detail="نشست نامعتبر یا منقضی شده است", headers={"WWW-Authenticate": "Bearer"})

    session = db.get(UserSession, payload["sid"])
    now = datetime.now(timezone.utc)
    if not session or session.user_id != payload["sub"] or session.revoked_at is not None:
        raise HTTPException(status_code=401, detail="نشست لغو شده است", headers={"WWW-Authenticate": "Bearer"})
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= now:
        raise HTTPException(status_code=401, detail="نشست منقضی شده است", headers={"WWW-Authenticate": "Bearer"})

    user = db.get(User, payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="کاربر غیرفعال یا نامعتبر است")
    # The slow-request monitor reads these strings after the endpoint finishes.
    request.state.auth_user_id = user.id
    request.state.auth_username = user.username
    request.state.auth_role = user.role
    request.state.auth_system_id = payload.get("sys")
    return user


def require_roles(*roles: str):
    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="شما مجوز انجام این عملیات را ندارید")
        return user
    return dependency


def can_view_case(user: User, case) -> bool:
    if user.role in {"ADMIN", "OPERATIONS_MANAGER"}:
        return True
    if user.role == "ACCOUNTING":
        return case.status in {"READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"} or case.created_by == user.id
    return case.created_by == user.id


def require_case_access(user: User, case):
    if not can_view_case(user, case):
        raise HTTPException(status_code=404, detail="پرونده یافت نشد")
