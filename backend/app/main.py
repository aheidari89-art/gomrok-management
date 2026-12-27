from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.api.router import router
from app.core.client_ip import client_ip
from app.core.config import settings
from app.core.rate_limit import (HEAVY_BUCKETS, SlidingWindowLimiter, DatabaseRateLimiter, RedisRateLimiter,
                                 create_redis_client, heavy_route_bucket, request_rate_limit_key)
from app.core.db_lock import STARTUP_LOCK_ID, advisory_lock
from starlette.concurrency import run_in_threadpool

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
if settings.sentry_dsn:
    sentry_sdk.init(dsn=settings.sentry_dsn, integrations=[FastApiIntegration()],
                    traces_sample_rate=settings.sentry_traces_sample_rate,
                    environment=settings.environment)
from app.core.security import hash_password
from app.services.upload_guard import MULTIPART_OVERHEAD_BYTES
from app.db.base import Base
from app.db.session import engine, SessionLocal
from app.models import User
from app.api.diagnostics import router as diagnostics_router
from app.services.audit import current_device_id
import logging
import time
import traceback
from urllib.parse import unquote_plus
from fastapi import Request
from app.services.backup import start_auto_backup_loop
from app.services.jobs import start_job_loop
from app.services.errors import record_error
from app.api.systems import router as systems_router
from app.services.tenancy import (ensure_default_system, seed_default_memberships, session_factory_for_system_id,
                                  system_id_for_request)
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
    backup_key = (settings.backup_encryption_key or "").strip()
    if len(backup_key) < 32 or any(marker in backup_key.lower() for marker in PLACEHOLDER_SECRET_MARKERS):
        raise RuntimeError("در محیط production باید BACKUP_ENCRYPTION_KEY قوی و اختصاصی تنظیم شود")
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
    if not settings.redis_url:
        logging.getLogger("gomrok").warning(
            "REDIS_URL is not set; rate limits fall back to PostgreSQL instead of shared Redis")


def _initialize_service() -> None:
    """One-time setup shared by every API worker (protected by a PostgreSQL advisory lock)."""
    from app.api.router import next_user_code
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_production_settings()
    with advisory_lock(engine, STARTUP_LOCK_ID):
        _initialize_service()
    run_background = settings.environment.lower() != "test" and settings.run_background_jobs
    stop_backups = start_auto_backup_loop(SessionLocal) if run_background else None
    stop_jobs = start_job_loop(SessionLocal) if run_background else None
    try:
        yield
    finally:
        if stop_backups:
            stop_backups.set()
        if stop_jobs:
            stop_jobs.set()


_api_docs_enabled = settings.environment.lower() != "production"
_API_DOC_PATHS = {"/docs", "/redoc", "/openapi.json"}
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
    "form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; upgrade-insecure-requests"
)
app = FastAPI(title=settings.app_name, version=settings.app_version,
              description="API سامانه جامع مدیریت عملیات گمرکی و ترخیص تریلی",
              docs_url="/docs" if _api_docs_enabled else None,
              redoc_url="/redoc" if _api_docs_enabled else None,
              openapi_url="/openapi.json" if _api_docs_enabled else None,
              lifespan=lifespan)

_rate_limit_redis_client = None


def _build_rate_limiters():
    """Use shared Redis for every worker/system when REDIS_URL is set.

    Without Redis, PostgreSQL keeps the counters shared across workers; local
    SQLite/test runs use the in-memory limiter. Redis errors fall back to the
    same shared store instead of failing requests.
    """
    global _rate_limit_redis_client
    redis_client = None
    if settings.redis_url:
        try:
            redis_client = create_redis_client(settings.redis_url, settings.redis_socket_timeout_seconds)
        except Exception:  # noqa: BLE001 - keep the API available when Redis is missing
            logging.getLogger("gomrok").warning(
                "Redis rate-limit client could not start; using fallback", exc_info=True)
    _rate_limit_redis_client = redis_client

    def fallback(limit: int, bucket: str):
        if engine.dialect.name == "postgresql":
            return DatabaseRateLimiter(limit, bucket=bucket)
        return SlidingWindowLimiter(limit)

    if redis_client is not None:
        def redis_limiter(limit: int, bucket: str):
            return RedisRateLimiter(
                limit, client=redis_client, bucket=bucket,
                prefix=settings.rate_limit_redis_prefix,
                timeout_seconds=settings.redis_socket_timeout_seconds,
                fallback=fallback(limit, bucket),
            )
        return (
            redis_limiter(settings.rate_limit_per_minute, "api"),
            {name: redis_limiter(settings.heavy_rate_limit_per_minute, f"heavy:{name}")
             for name in HEAVY_BUCKETS},
        )
    if engine.dialect.name == "postgresql":
        return (
            DatabaseRateLimiter(settings.rate_limit_per_minute, bucket="api"),
            {name: DatabaseRateLimiter(settings.heavy_rate_limit_per_minute, bucket=f"heavy:{name}")
             for name in HEAVY_BUCKETS},
        )
    return (
        SlidingWindowLimiter(settings.rate_limit_per_minute),
        {name: SlidingWindowLimiter(settings.heavy_rate_limit_per_minute) for name in HEAVY_BUCKETS},
    )


_rate_limiter, _heavy_limiters = _build_rate_limiters()


async def _limiter_allow(limiter, key: str) -> bool:
    if isinstance(limiter, (DatabaseRateLimiter, RedisRateLimiter)):
        return await run_in_threadpool(limiter.allow, key)
    return limiter.allow(key)


class UploadSizeLimitMiddleware:
    """Reject an oversized body before multipart parsing spools it to disk.

    Content-Length is checked first; the receive wrapper also bounds chunked bodies
    that carry no Content-Length header.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            await self.app(scope, receive, send)
            return
        limit = int(settings.max_upload_bytes) + MULTIPART_OVERHEAD_BYTES
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    if int(value) > limit:
                        await self._reject(scope, receive, send)
                        return
                except ValueError:
                    pass
        received = 0
        exceeded = False

        async def limited_receive():
            nonlocal received, exceeded
            if exceeded:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            # FastAPI turns body-parsing failures into a 400; drop that response so the
            # request still ends as 413 once the downstream handler unwinds.
            if not exceeded:
                await send(message)

        await self.app(scope, limited_receive, guarded_send)
        if exceeded:
            await self._reject(scope, receive, send)

    @staticmethod
    async def _reject(scope, receive, send):
        response = JSONResponse(status_code=413, content={"detail": "حجم درخواست از حد مجاز بیشتر است"})
        await response(scope, receive, send)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Reject a client IP that sends more than settings.rate_limit_per_minute requests in a minute.

    /ready is not under /api, so container readiness probes are never limited.
    """

    async def dispatch(self, request, call_next):
        if request.url.path.startswith("/api/"):
            ip = client_ip(request)
            # The desktop app calls its own bundled service on loopback; a large offline
            # sync must not throttle itself. A proxied request that carries forwarded headers
            # is not skipped, even when the proxy runs on the same machine.
            forwarded = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip")
            if ip in {"127.0.0.1", "::1"} and not forwarded:
                return await call_next(request)
            key = request_rate_limit_key(request, ip)
            bucket = heavy_route_bucket(request.method, request.url.path)
            if bucket and settings.heavy_rate_limit_per_minute > 0:
                limiter = _heavy_limiters[bucket]
                if not await _limiter_allow(limiter, key):
                    return JSONResponse(status_code=429, content={
                        "detail": "این عملیات سنگین است و تعداد دفعات آن بیش از حد مجاز شده؛ کمی بعد دوباره تلاش کنید"},
                        headers={"Retry-After": str(limiter.retry_after(key))})
            if settings.rate_limit_per_minute > 0 and not await _limiter_allow(_rate_limiter, key):
                return JSONResponse(status_code=429, content={
                    "detail": "تعداد درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید"},
                    headers={"Retry-After": str(_rate_limiter.retry_after(key))})
        return await call_next(request)


# Added before CORS, so CORS stays the outer layer and a 429 still carries CORS headers.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
# Inside CORS so a 413 still carries CORS headers, and outside the router so the body is
# rejected before multipart parsing writes it to disk.
app.add_middleware(UploadSizeLimitMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list,
                   allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
                   allow_headers=["Authorization", "Content-Type", "If-Match", "If-None-Match", "X-Device-ID", "X-App-Version", "X-System", "Idempotency-Key", "X-Local-Token", "X-Backup-Password"],
                   expose_headers=["Content-Disposition", "Retry-After", "ETag", "X-Export-Batch-Id", "X-Export-Batch-Number",
                                   "X-Export-SHA256", "X-Idempotent-Replay", "X-Response-Time-Ms"])

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")
_SENSITIVE_QUERY_WORDS = ("password", "token", "secret")


def redact_query_string(raw: str) -> str:
    """Hide secret query values before a slow-request record is stored."""
    if not raw:
        return ""
    parts: list[str] = []
    for item in raw.split("&"):
        key, sep, _value = item.partition("=")
        name = unquote_plus(key).lower()
        parts.append(f"{key}{sep}***" if sep and any(word in name for word in _SENSITIVE_QUERY_WORDS) else item)
    return "&".join(parts)[:500]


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
    if request.url.path.startswith("/api/"):
        response.headers["X-Response-Time-Ms"] = str(int(round(elapsed_ms)))
    if threshold > 0 and request.url.path.startswith("/api/") and elapsed_ms >= threshold:
        try:
            # Group dynamic routes by their template (/api/cases/{case_id}) so the
            # monitor does not create one group for every individual record id.
            matched = request.scope.get("route")
            route_path = getattr(matched, "path", None)
            if route_path:
                monitor_path = route_path if route_path.startswith("/api/") else "/api" + route_path
            else:
                monitor_path = request.url.path
            # Never run a synchronous database write on the event loop: one slow
            # commit must not stall every other request on this worker.
            await run_in_threadpool(
                record_error,
                "slow", "درخواست کند",
                detail=f"{request.method} {request.url.path} in {int(round(elapsed_ms))} ms (status {response.status_code})",
                path=monitor_path, method=request.method, status_code=response.status_code,
                duration_ms=int(round(elapsed_ms)),
                user=getattr(request.state, "auth_username", None),
                user_id=getattr(request.state, "auth_user_id", None),
                device_id=(request.headers.get("X-Device-ID") or "")[:100] or None,
                app_version=(request.headers.get("X-App-Version") or settings.app_version)[:40],
                user_agent=(request.headers.get("user-agent") or "")[:300] or None,
                context={"query": redact_query_string(str(request.url.query))},
                system_id=system_id_for_request(request),
                db=getattr(request.state, "db_session", None),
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
    # Swagger/ReDoc in development load inline scripts and CDN assets, so only their own pages
    # skip the strict policy. Production closes those routes and sends CSP on every response.
    if not (_api_docs_enabled and request.url.path.rstrip("/") in _API_DOC_PATHS):
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    if request.url.path.startswith("/api/") and "Cache-Control" not in response.headers:
        # Endpoints such as /api/sync/bootstrap set a private revalidation policy for ETag/304;
        # everything else keeps the default no-store rule.
        response.headers["Cache-Control"] = "no-store"
    if settings.environment.lower() == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

@app.exception_handler(StarletteHTTPException)
async def localized_http_error(request: Request, exc: StarletteHTTPException):
    """Return API error messages with the current system's custom titles."""
    detail = exc.detail
    if isinstance(detail, str) and detail:
        try:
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
    ref = await run_in_threadpool(
        record_error, "server", f"{type(exc).__name__}: {exc}", traceback.format_exc(), request.url.path,
        system_id=system_id_for_request(request),
        db=getattr(request.state, "db_session", None),
    )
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
    if settings.redis_url:
        checks["redis"] = "unavailable"
        try:
            if _rate_limit_redis_client is not None and _rate_limit_redis_client.ping():
                checks["redis"] = "connected"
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
