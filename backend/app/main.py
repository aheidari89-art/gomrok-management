from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.api.router import router
from app.core.client_ip import client_ip
from app.core.config import settings
from app.core.rate_limit import HEAVY_BUCKETS, SlidingWindowLimiter, heavy_route_bucket

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
if settings.sentry_dsn:
    sentry_sdk.init(dsn=settings.sentry_dsn, integrations=[FastApiIntegration()],
                    traces_sample_rate=settings.sentry_traces_sample_rate,
                    environment=settings.environment)
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import engine, SessionLocal
from app.models import User
from app.api.diagnostics import router as diagnostics_router
from app.services.audit import current_device_id
import logging
import time
import traceback
from fastapi import Request
from app.services.backup import start_auto_backup_loop
from app.services.errors import record_error
from app.api.systems import router as systems_router
from app.services.tenancy import (ensure_default_system, seed_default_memberships, system_id_for_request)
from app.services.labels import ensure_system_labels, load_labels, localize_text
import re


def _attach_service_log():
    log_path = Path(settings.service_log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    target = str(log_path.resolve())
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        if any(getattr(h, "baseFilename", None) == target for h in logger.handlers):
            continue
        handler = logging.FileHandler(target, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
        if logger.level == logging.NOTSET or logger.level > logging.INFO:
            logger.setLevel(logging.INFO)
    logging.getLogger("gomrok").info("service log started")


PLACEHOLDER_SECRET_MARKERS = ("change_this", "change_me", "replace_with", "change-me")


def validate_production_settings() -> None:
    """Refuse to start production with placeholder secrets, SQLite or wildcard CORS."""
    if settings.environment.lower() != "production":
        return
    secret = settings.jwt_secret_key
    if len(secret) < 48 or any(marker in secret.lower() for marker in PLACEHOLDER_SECRET_MARKERS):
        raise RuntimeError("در محیط production باید JWT_SECRET_KEY قوی و اختصاصی تنظیم شود")
    if settings.database_url.startswith("sqlite") and not settings.single_user_mode:
        raise RuntimeError("در محیط production استفاده از PostgreSQL الزامی است")
    if "*" in settings.cors_origin_list:
        raise RuntimeError("CORS wildcard در محیط production مجاز نیست")
    try:
        db_password = make_url(settings.database_url).password or ""
    except Exception:  # noqa: BLE001 - the database connection will report an invalid URL
        db_password = ""
    if any(marker in db_password.lower() for marker in PLACEHOLDER_SECRET_MARKERS):
        raise RuntimeError("در محیط production باید POSTGRES_PASSWORD قوی و اختصاصی تنظیم شود")
    if any(marker in settings.bootstrap_admin_password.lower() for marker in PLACEHOLDER_SECRET_MARKERS):
        raise RuntimeError("در محیط production باید BOOTSTRAP_ADMIN_PASSWORD را از مقدار نمونه تغییر دهید")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.api.router import next_user_code
    validate_production_settings()
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.export_dir).mkdir(parents=True, exist_ok=True)
    if settings.service_log_to_file:
        _attach_service_log()
    if settings.database_url.startswith("sqlite:///"):
        # A dedicated local database lives in a folder the installer may not have created yet.
        db_file = settings.database_url.removeprefix("sqlite:///")
        if db_file and db_file != ":memory:":
            Path(db_file).expanduser().parent.mkdir(parents=True, exist_ok=True)
    # Development convenience; production schema is managed by Alembic. The single-user edition owns its
    # SQLite file and has no Alembic step, so it upgrades itself with create_all + the same guards.
    env_name = settings.environment.lower()
    if env_name == "development" or (settings.single_user_mode and env_name != "test"):
        Base.metadata.create_all(bind=engine)
        # Desktop runs without Alembic: apply the triggers / constraint changes of the
        # migrations too, so desktop and Docker give the same guarantees.
        from app.db.schema_guards import apply_development_guards
        apply_development_guards(engine)
    ensure_default_system()
    if env_name not in {"test", "development"}:
        from app.services.tenancy import upgrade_tenant_databases
        upgrade_tenant_databases()
    with SessionLocal() as db:
        bootstrap_username = settings.bootstrap_admin_username.strip().lower()
        if not bootstrap_username or len(bootstrap_username) > 80:
            raise RuntimeError("BOOTSTRAP_ADMIN_USERNAME باید نام کاربری معتبر باشد")
        admin = db.scalar(select(User).where(User.username == bootstrap_username))
        if not admin:
            db.add(User(id=str(uuid4()), username=bootstrap_username,
                        password_hash=hash_password(settings.bootstrap_admin_password, enforce_policy=False),
                        full_name=settings.bootstrap_admin_name, role="ADMIN", is_active=True,
                        user_code=next_user_code(db)))
            db.commit()
        elif settings.bootstrap_admin_reset:
            admin.password_hash = hash_password(settings.bootstrap_admin_password, enforce_policy=False)
            admin.is_active = True
            admin.role = "ADMIN"
            for field in ("failed_login_attempts", "failed_logins"):
                if hasattr(admin, field):
                    setattr(admin, field, 0)
            for field in ("locked_until", "lockout_until"):
                if hasattr(admin, field):
                    setattr(admin, field, None)
            db.commit()
    seed_default_memberships()
    with SessionLocal() as db:
        if ensure_system_labels(db):
            db.commit()
    stop_backups = start_auto_backup_loop(SessionLocal) if settings.environment.lower() != "test" else None
    yield
    if stop_backups:
        stop_backups.set()


_api_docs_enabled = settings.environment.lower() != "production"
app = FastAPI(title=settings.app_name, version=settings.app_version,
              description="API سامانه جامع مدیریت عملیات گمرکی و ترخیص تریلی",
              docs_url="/docs" if _api_docs_enabled else None,
              redoc_url="/redoc" if _api_docs_enabled else None,
              openapi_url="/openapi.json" if _api_docs_enabled else None,
              lifespan=lifespan)

_rate_limiter = SlidingWindowLimiter(settings.rate_limit_per_minute)
_heavy_limiters = {name: SlidingWindowLimiter(settings.heavy_rate_limit_per_minute) for name in HEAVY_BUCKETS}


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Reject a client IP that sends more than settings.rate_limit_per_minute requests in a minute.

    /ready is not under /api, so container readiness probes are never limited.
    """

    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/api/"):
            key = client_ip(request)
            # The desktop app calls its own bundled service on loopback; a large offline
            # sync must not throttle itself. Remote callers keep both limits.
            if key in {"127.0.0.1", "::1"}:
                return await call_next(request)
            bucket = heavy_route_bucket(request.method, request.url.path)
            if bucket and settings.heavy_rate_limit_per_minute > 0:
                limiter = _heavy_limiters[bucket]
                if not limiter.allow(key):
                    return JSONResponse(status_code=429, content={
                        "detail": "این عملیات سنگین است و تعداد دفعات آن بیش از حد مجاز شده؛ کمی بعد دوباره تلاش کنید"},
                        headers={"Retry-After": str(limiter.retry_after(key))})
            if settings.rate_limit_per_minute > 0 and not _rate_limiter.allow(key):
                return JSONResponse(status_code=429, content={
                    "detail": "تعداد درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید"},
                    headers={"Retry-After": str(_rate_limiter.retry_after(key))})
        return await call_next(request)


# Added before CORS, so CORS stays the outer layer and a 429 still carries CORS headers.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list,
                   allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type", "If-Match", "X-Device-ID", "X-App-Version", "X-System", "Idempotency-Key", "X-Local-Token"],
                   expose_headers=["Content-Disposition", "Retry-After", "X-Export-Batch-Id", "X-Export-Batch-Number",
                                   "X-Export-SHA256", "X-Idempotent-Replay", "X-Response-Time-Ms"])

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")


@app.middleware("http")
async def device_context(request, call_next):
    raw = (request.headers.get("X-Device-ID") or "").strip()
    token = current_device_id.set(raw if _DEVICE_ID_RE.fullmatch(raw) else None)
    try:
        return await call_next(request)
    finally:
        current_device_id.reset(token)


@app.middleware("http")
async def slow_request_monitor(request, call_next):
    """Record API requests that are slower than the configured threshold in the error monitor."""
    started = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started) * 1000
    threshold = settings.slow_request_ms
    if threshold > 0 and request.url.path.startswith("/api/") and elapsed_ms >= threshold:
        try:
            record_error(
                "slow", "درخواست کند",
                detail=f"{request.method} {request.url.path} in {int(round(elapsed_ms))} ms (status {response.status_code})",
                path=request.url.path, method=request.method, status_code=response.status_code,
                duration_ms=int(round(elapsed_ms)),
                user=getattr(request.state, "auth_username", None),
                user_id=getattr(request.state, "auth_user_id", None),
                device_id=(request.headers.get("X-Device-ID") or "")[:100] or None,
                app_version=(request.headers.get("X-App-Version") or settings.app_version)[:40],
                user_agent=(request.headers.get("user-agent") or "")[:300] or None,
                context={"query": str(request.url.query)[:500]},
                system_id=system_id_for_request(request),
            )
        except Exception:  # noqa: BLE001 - monitoring must never break a response
            pass
    return response

@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    if settings.environment.lower() == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

from starlette.exceptions import HTTPException as StarletteHTTPException


@app.exception_handler(StarletteHTTPException)
async def localized_http_error(request: Request, exc: StarletteHTTPException):
    """Return API error messages with the current system's custom titles."""
    detail = exc.detail
    if isinstance(detail, str) and detail:
        try:
            from app.services.tenancy import session_factory_for_system_id
            factory = session_factory_for_system_id(system_id_for_request(request))
            with factory() as db:
                detail = localize_text(detail, load_labels(db))
        except Exception:  # noqa: BLE001 - keep the original error message available
            pass
    return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=exc.headers)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Any unexpected failure is logged with a short reference and returned as a clear Persian message."""
    logging.getLogger("gomrok").exception("unhandled error on %s", request.url.path)
    ref = record_error("server", f"{type(exc).__name__}: {exc}", traceback.format_exc(), request.url.path,
                       system_id=system_id_for_request(request))
    return JSONResponse(status_code=500, content={
        "detail": f"خطای داخلی سامانه رخ داد. کد پیگیری: {ref}. این کد را به مدیر سیستم اعلام کنید.", "error_ref": ref})

app.include_router(router, prefix="/api")
app.include_router(systems_router, prefix="/api")
app.include_router(diagnostics_router, prefix="/api")

@app.get("/")
def root():
    payload = {"name": settings.app_name, "version": settings.app_version, "api": "/api"}
    if _api_docs_enabled:
        payload["docs"] = "/docs"
    return payload

@app.get("/ready")
def readiness():
    """Readiness: every dependency the service needs to work is usable.

    A monitor can call this path and alert on any non-200 answer. The body names
    the failed part so the first diagnosis needs no log search.
    """
    from app.db.session import engine
    checks = {"database": "unavailable", "upload_dir": "unavailable", "export_dir": "unavailable"}
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        checks["database"] = "connected"
    except Exception:
        pass
    for key, folder in (("upload_dir", settings.upload_dir), ("export_dir", settings.export_dir)):
        try:
            path = Path(folder)
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".ready"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            checks[key] = "writable"
        except Exception:
            pass
    ok = all(value in {"connected", "writable"} for value in checks.values())
    return JSONResponse(status_code=200 if ok else 503, content={
        "status": "ready" if ok else "not_ready", "database": checks["database"],
        "checks": checks, "version": settings.app_version})
