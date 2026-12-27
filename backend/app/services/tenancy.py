"""Multi-system tenancy: one control registry in the main database and one independent database per system.

The main/default system keeps using ``settings.database_url`` and the existing upload/export folders, so a
single-system deployment behaves exactly as before. Each extra system gets its own database (SQLite file or
PostgreSQL database), its own folder under ``settings.systems_dir``, and its own users/sessions/data. The
registry tables (systems, system_memberships) live in the main database; every tenant database also has the
full application schema because it is a separate, self-contained installation.
"""
from __future__ import annotations

import logging
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import jwt
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, func, or_, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import normalize_database_url, settings
from app.db.base import Base
from app.db.session import SessionLocal, make_engine, make_session_factory
from app.models import AppSystem, SystemMembership, User, utcnow
from app.services.labels import ensure_system_labels

DEFAULT_SYSTEM_ID = "00000000-0000-0000-0000-000000000001"
SYSTEM_ROLES = {"ADMIN", "OPERATIONS_MANAGER", "RECORDER", "ACCOUNTING"}
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_engine_lock = threading.Lock()
_tenant_factories: dict[str, sessionmaker] = {}
_tenant_engines: dict[str, Engine] = {}

log = logging.getLogger("gomrok")


def default_system_info() -> dict:
    return {
        "id": DEFAULT_SYSTEM_ID,
        "slug": (settings.default_system_slug or "default").strip().lower() or "default",
        "name": settings.default_system_name or "سامانه اصلی",
        "is_default": True,
        "is_active": True,
        "database_url": settings.database_url,
    }


def system_info_from_row(row: AppSystem) -> dict:
    return {
        "id": row.id, "slug": row.slug, "name": row.name, "is_default": bool(row.is_default),
        "is_active": bool(row.is_active), "database_url": row.database_url,
    }


def public_system_info(system: dict) -> dict:
    return {"id": system["id"], "slug": system["slug"], "name": system["name"],
            "is_default": bool(system.get("is_default"))}


def set_request_system(request: Request | None, db: Session, system: dict) -> None:
    if request is not None:
        request.state.system_id = system["id"]
        request.state.system_slug = system["slug"]
        request.state.system_name = system["name"]
        request.state.system = system
        request.state.is_default_system = bool(system.get("is_default"))
    db.info["system_id"] = system["id"]
    db.info["system_slug"] = system["slug"]
    db.info["system_name"] = system["name"]
    db.info["is_default_system"] = bool(system.get("is_default"))


def ensure_default_system() -> None:
    """Create the registry row for the main database once. Never touches tenant databases."""
    with SessionLocal() as db:
        row = db.get(AppSystem, DEFAULT_SYSTEM_ID)
        if row is None:
            slug = default_system_info()["slug"]
            row = db.scalar(select(AppSystem).where(func.lower(AppSystem.slug) == slug))
            if row is None:
                row = AppSystem(id=DEFAULT_SYSTEM_ID, slug=slug, name=settings.default_system_name,
                                database_url=settings.database_url, is_active=True, is_default=True)
                db.add(row)
            else:
                row.is_default = True
                row.is_active = True
                row.database_url = settings.database_url
            db.commit()
            row = db.get(AppSystem, DEFAULT_SYSTEM_ID) or db.scalar(
                select(AppSystem).where(func.lower(AppSystem.slug) == slug))
        elif row.is_default and row.database_url != settings.database_url:
            row.database_url = settings.database_url
            db.commit()


def seed_default_memberships() -> None:
    """Make sure every user of the main database appears in the default system membership list."""
    with SessionLocal() as db:
        row = db.get(AppSystem, DEFAULT_SYSTEM_ID)
        if row is None:
            return
        users = db.scalars(select(User)).all()
        existing = {m.user_id: m for m in db.scalars(
            select(SystemMembership).where(SystemMembership.system_id == DEFAULT_SYSTEM_ID)).all()}
        for user in users:
            username = (user.username or "").strip().lower()
            item = existing.get(user.id)
            if item is None:
                other = db.scalar(select(SystemMembership.id).where(
                    func.lower(SystemMembership.username) == username).limit(1))
                if other is not None:
                    log.warning("username %s already belongs to another system; default membership skipped",
                                username)
                    continue
                item = SystemMembership(id=str(uuid4()), system_id=DEFAULT_SYSTEM_ID, user_id=user.id,
                                        username=username, full_name=user.full_name, role=user.role,
                                        is_active=bool(user.is_active))
                db.add(item)
            else:
                item.username = username
                item.full_name = user.full_name
                item.role = user.role
                item.is_active = bool(user.is_active)
                item.updated_at = utcnow()
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            log.warning("default membership sync skipped because of a username conflict", exc_info=True)


def username_used_by_other_system(username: str, system_id: str | None = None) -> bool:
    """A username belongs to exactly one system. Check registry memberships and the default users table."""
    value = (username or "").strip().lower()
    if not value:
        return False
    with SessionLocal() as db:
        stmt = select(SystemMembership.id).where(func.lower(SystemMembership.username) == value)
        if system_id:
            stmt = stmt.where(SystemMembership.system_id != system_id)
        if db.scalar(stmt) is not None:
            return True
        if system_id != DEFAULT_SYSTEM_ID:
            if db.scalar(select(User.id).where(func.lower(User.username) == value)) is not None:
                return True
    return False


def upsert_membership(db: Session, system_id: str, user: User, role: str | None = None, *,
                      active: bool = True) -> SystemMembership:
    """Create or update one user's registry row in a system (the caller commits)."""
    username = user.username.strip().lower()
    item = db.scalar(select(SystemMembership).where(
        SystemMembership.system_id == system_id, SystemMembership.user_id == user.id))
    duplicate_stmt = select(SystemMembership.id).where(func.lower(SystemMembership.username) == username)
    if item is not None:
        duplicate_stmt = duplicate_stmt.where(SystemMembership.id != item.id)
    if db.scalar(duplicate_stmt.limit(1)) is not None:
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است")
    if item is None:
        item = SystemMembership(id=str(uuid4()), system_id=system_id, user_id=user.id,
                                username=username, full_name=user.full_name, role=role or user.role,
                                is_active=bool(active and user.is_active))
        db.add(item)
    else:
        item.username = username
        item.full_name = user.full_name
        item.role = role or user.role
        item.is_active = bool(active and user.is_active)
        item.updated_at = utcnow()
    return item


def claim_membership(system_id: str, *, user_id: str, username: str, full_name: str,
                     role: str | None = None, is_active: bool = True) -> tuple[SystemMembership, bool]:
    """Reserve a username for one system in the control database.

    The unique indexes on system_memberships make this the cross-system lock: two concurrent
    requests for the same username cannot both commit. The caller creates the local user only
    after this succeeds, and calls release_membership if the local write fails.
    Returns (membership, created).
    """
    value = (username or "").strip().lower()
    if not value:
        raise HTTPException(422, "نام کاربری را وارد کنید")
    with SessionLocal() as db:
        item = db.scalar(select(SystemMembership).where(
            SystemMembership.system_id == system_id, SystemMembership.user_id == user_id))
        created = item is None
        if item is None:
            duplicate = db.scalar(select(SystemMembership.id).where(
                func.lower(SystemMembership.username) == value).limit(1))
            if duplicate is not None:
                raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است")
            item = SystemMembership(id=str(uuid4()), system_id=system_id, user_id=user_id,
                                    username=value, full_name=full_name, role=role or "RECORDER",
                                    is_active=bool(is_active))
            db.add(item)
        else:
            item.username = value
            item.full_name = full_name
            item.role = role or item.role
            item.is_active = bool(is_active)
            item.updated_at = utcnow()
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است") from exc
        return item, created


def release_membership(system_id: str, user_id: str) -> None:
    """Best-effort undo of a new username claim when creating the local account fails."""
    try:
        with SessionLocal() as db:
            item = db.scalar(select(SystemMembership).where(
                SystemMembership.system_id == system_id, SystemMembership.user_id == user_id))
            if item is not None:
                db.delete(item)
                db.commit()
    except Exception:  # noqa: BLE001 - keep the original error visible to the caller
        log.warning("could not release username claim for user %s", user_id, exc_info=True)


@contextmanager
def claimed_membership(system_id: str, user: User, *, role: str | None = None):
    """Reserve a username in the registry and undo a new claim if the local write fails."""
    _, claimed = claim_membership(system_id, user_id=user.id, username=user.username,
                                  full_name=user.full_name, role=role or user.role,
                                  is_active=bool(user.is_active))
    try:
        yield
    except BaseException:
        if claimed:
            release_membership(system_id, user.id)
        raise


def sync_membership(system_id: str | None, user: User, *, active: bool = True) -> None:
    """Keep the registry membership row aligned with the user row of a system (best effort).

    A user belongs to one system only: if the same username or user id already exists in another
    system, no second membership row is written.
    """
    if not system_id:
        return
    username = user.username.strip().lower()
    try:
        with SessionLocal() as db:
            other = db.scalar(select(SystemMembership.id).where(
                SystemMembership.system_id != system_id,
                or_(func.lower(SystemMembership.username) == username, SystemMembership.user_id == user.id)))
            if other is not None:
                log.warning("username %s already belongs to another system; membership not copied", username)
                return
            upsert_membership(db, system_id, user, active=active)
            db.commit()
    except Exception:  # noqa: BLE001 - keep user management working even if the registry write fails
        log.warning("could not sync system membership for user %s", user.id, exc_info=True)


def _active_system_by_id(system_id: str) -> dict:
    if system_id == DEFAULT_SYSTEM_ID:
        return default_system_info()
    with SessionLocal() as db:
        row = db.get(AppSystem, system_id)
        if row is None:
            raise HTTPException(401, "سیستم معتبر نیست؛ دوباره وارد شوید")
        if not row.is_active:
            raise HTTPException(403, "این سیستم غیرفعال شده است")
        return system_info_from_row(row)


def _active_system_by_slug(slug: str) -> dict:
    with SessionLocal() as db:
        row = db.scalar(select(AppSystem).where(func.lower(AppSystem.slug) == slug.strip().lower()))
        if row is None:
            raise HTTPException(404, "سیستم انتخاب‌شده یافت نشد")
        if not row.is_active:
            raise HTTPException(403, "این سیستم غیرفعال است")
        return system_info_from_row(row)


def get_system_by_slug(slug: str | None) -> dict:
    default_slug = default_system_info()["slug"]
    value = (slug or "").strip().lower() or default_slug
    if value == default_slug:
        with SessionLocal() as db:
            row = db.get(AppSystem, DEFAULT_SYSTEM_ID)
            if row is not None and row.is_active:
                return system_info_from_row(row)
        return default_system_info()
    return _active_system_by_slug(value)


def session_factory_for_system_id(system_id: str) -> sessionmaker:
    if system_id == DEFAULT_SYSTEM_ID:
        return SessionLocal
    with _engine_lock:
        cached = _tenant_factories.get(system_id)
        if cached is not None:
            return cached
    system = _active_system_by_id(system_id)
    url = system["database_url"]
    with _engine_lock:
        cached = _tenant_factories.get(system_id)
        if cached is not None:
            return cached
        tenant_engine = make_engine(url)
        factory = make_session_factory(tenant_engine)
        _tenant_engines[system_id] = tenant_engine
        _tenant_factories[system_id] = factory
        return factory


def list_tenant_systems(session_factory) -> list[dict]:
    """Every registered non-default system in slug order, including inactive ones."""
    with session_factory() as db:
        rows = db.scalars(select(AppSystem).where(
            AppSystem.is_default.is_(False)).order_by(AppSystem.slug)).all()
        return [system_info_from_row(row) for row in rows]


@contextmanager
def system_session_factory(session_factory, system: dict | None):
    """Yield a session factory for the main system (None) or one tenant system.

    Inactive systems still need their automatic backups and pending export jobs,
    so the tenant database is opened directly when the active-system lookup refuses it.
    """
    engine = None
    try:
        if system is None:
            yield session_factory
            return
        try:
            factory = session_factory_for_system_id(system["id"])
        except HTTPException:
            engine = make_engine(system["database_url"])
            factory = make_session_factory(engine)
        yield factory
    finally:
        if engine is not None:
            engine.dispose()


def evict_system_cache(system_id: str) -> None:
    with _engine_lock:
        engine = _tenant_engines.pop(system_id, None)
        _tenant_factories.pop(system_id, None)
    if engine is not None:
        engine.dispose()


def _token_claims(request: Request) -> tuple[bool, str | None]:
    """Return (has_bearer_header, system_id_claim_or_None). Invalid tokens are treated as no valid system."""
    authorization = request.headers.get("authorization") or ""
    if not authorization.lower().startswith("bearer "):
        return False, None
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        return True, None
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm],
                             options={"verify_exp": False})
        if payload.get("typ") != "access":
            return True, None
        return True, payload.get("sys")
    except Exception:  # noqa: BLE001 - an invalid token is rejected later by get_current_user
        return True, None


def get_db_for_request(request: Request):
    """FastAPI dependency: pick the session factory for the token's system (or X-System for login)."""
    default = default_system_info()
    has_bearer, token_system_id = _token_claims(request)
    if has_bearer:
        system = _active_system_by_id(token_system_id) if token_system_id else default
    else:
        slug = (request.headers.get("X-System") or "").strip().lower()
        if slug and slug != default["slug"]:
            system = _active_system_by_slug(slug)
        else:
            system = default
    factory = session_factory_for_system_id(system["id"])
    db = factory()
    set_request_system(request, db, system)
    request.state.db_session = db
    try:
        yield db
    finally:
        db.close()


def system_id_for_request(request: Request) -> str:
    """Best-effort system id for error monitoring. Never raises."""
    value = getattr(request.state, "system_id", None)
    if value:
        return value
    try:
        has_bearer, token_system_id = _token_claims(request)
        if has_bearer and token_system_id:
            return token_system_id
        if not has_bearer:
            slug = (request.headers.get("X-System") or "").strip().lower()
            if slug and slug != default_system_info()["slug"]:
                with SessionLocal() as db:
                    row = db.scalar(select(AppSystem).where(func.lower(AppSystem.slug) == slug))
                    if row is not None:
                        return row.id
    except Exception:  # noqa: BLE001 - monitoring helper must never break a response
        pass
    return DEFAULT_SYSTEM_ID


@contextmanager
def tenant_context(slug: str | None, request: Request | None = None):
    """Open a session on the database of ``slug`` for login/refresh (before a token exists)."""
    if settings.single_user_mode:
        slug = default_system_info()["slug"]
    system = get_system_by_slug(slug)
    factory = session_factory_for_system_id(system["id"])
    db = factory()
    set_request_system(request, db, system)
    if request is not None:
        request.state.db_session = db
    try:
        yield db, system
    finally:
        db.close()


def tenant_storage_dir(db: Session | None, kind: str) -> Path:
    """Per-system folder for documents, exports or the accounting inbox."""
    if db is None or db.info.get("is_default_system", True):
        base = {"documents": settings.upload_dir, "exports": settings.export_dir,
                "accounting_inbox": settings.accounting_inbox_dir}.get(kind, settings.export_dir)
        path = Path(base)
    else:
        slug = db.info.get("system_slug") or db.info.get("system_id") or "system"
        path = Path(settings.systems_dir) / slug / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def tenant_upload_dir(db: Session | None) -> Path:
    return tenant_storage_dir(db, "documents")


def tenant_export_dir(db: Session | None) -> Path:
    return tenant_storage_dir(db, "exports")


def tenant_inbox_dir(db: Session | None) -> Path:
    return tenant_storage_dir(db, "accounting_inbox")


def ensure_system_storage(slug: str) -> None:
    for kind in ("documents", "exports", "accounting_inbox"):
        (Path(settings.systems_dir) / slug / kind).mkdir(parents=True, exist_ok=True)


def validate_system_slug(raw: str | None, name: str) -> str:
    value = (raw or "").strip().lower()
    if not value:
        latin = re.sub(r"[^a-z0-9]+", "-", (name or "system").lower()).strip("-")
        value = latin[:30] if latin else f"system-{uuid4().hex[:6]}"
    if not _SLUG_RE.fullmatch(value):
        raise HTTPException(422, "شناسه سیستم باید ۱ تا ۴۰ نویسه انگلیسی کوچک، عدد، خط تیره یا زیرخط باشد")
    return value


def system_exists_by_slug(db: Session, slug: str) -> bool:
    return db.scalar(select(AppSystem.id).where(func.lower(AppSystem.slug) == slug.lower())) is not None


def _quote_identifier(connection, value: str) -> str:
    return connection.dialect.identifier_preparer.quote_identifier(value)


def _drop_postgres_database(connection, name: str) -> None:
    db_ident = _quote_identifier(connection, name)
    try:
        connection.execute(text(f"DROP DATABASE IF EXISTS {db_ident} WITH (FORCE)"))
    except Exception:  # noqa: BLE001 - PostgreSQL older than 13 has no WITH (FORCE)
        connection.execute(text(f"DROP DATABASE IF EXISTS {db_ident}"))


def _grant_tenant_database_access(connection, admin_url, base, new_db: str) -> None:
    """Let the main application user create its tables in a database made by another role."""
    app_user = base.username
    if not app_user:
        return
    current_user = connection.execute(text("SELECT current_user")).scalar()
    if current_user == app_user:
        return
    db_ident = _quote_identifier(connection, new_db)
    user_ident = _quote_identifier(connection, app_user)
    try:
        connection.execute(text(f"ALTER DATABASE {db_ident} OWNER TO {user_ident}"))
        return
    except Exception:  # noqa: BLE001 - a CREATEDB-only admin is not a member of the app role
        log.warning("could not transfer ownership of %s to %s; granting schema access instead", new_db, app_user)
    connection.execute(text(f"GRANT ALL PRIVILEGES ON DATABASE {db_ident} TO {user_ident}"))
    target_engine = create_engine(admin_url.set(database=new_db), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with target_engine.connect() as target_connection:
            target_connection.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {user_ident}"))
    finally:
        target_engine.dispose()


def target_database_url(slug: str) -> str:
    """Create the empty database/file for a new system and return its SQLAlchemy URL."""
    base = make_url(normalize_database_url(settings.database_url))
    backend = base.get_backend_name()
    if backend == "sqlite":
        # SQLite is only for the single-user desktop edition and local dev/tests.
        # Multi-user/multi-system production deployments must use PostgreSQL.
        if settings.environment.lower() not in {"development", "test"}:
            raise HTTPException(409, "چند سیستم روی SQLite پشتیبانی نمی‌شود؛ برای استقرار چندسیستمی PostgreSQL لازم است")
        database = base.database or ""
        if not database or database == ":memory:":
            raise HTTPException(409, "در حالت پایگاه داده حافظه‌ای امکان ساخت سیستم جدید وجود ندارد")
        folder = Path(settings.systems_dir).expanduser().resolve()
        folder.mkdir(parents=True, exist_ok=True)
        new_path = folder / f"{slug}.sqlite3"
        if new_path.exists():
            raise HTTPException(409, "فایل پایگاه داده این سیستم از قبل وجود دارد")
        return f"sqlite:///{new_path.as_posix()}"
    if backend == "postgresql":
        base_db = base.database or "gomrok"
        suffix = f"_{slug}"
        new_db = f"{base_db[:max(1, 63 - len(suffix))]}{suffix}"
        admin_source = normalize_database_url(settings.systems_admin_database_url or settings.database_url)
        admin_url = make_url(admin_source)
        if (admin_url.host, admin_url.port or 5432) != (base.host, base.port or 5432):
            raise HTTPException(500, "نشانی SYSTEMS_ADMIN_DATABASE_URL باید همان سرور PostgreSQL دیتابیس اصلی باشد")
        admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
        try:
            with admin_engine.connect() as connection:
                exists = connection.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                            {"name": new_db}).scalar()
                if exists:
                    raise HTTPException(409, "پایگاه داده این سیستم از قبل روی سرور وجود دارد")
                db_ident = _quote_identifier(connection, new_db)
                try:
                    connection.execute(text(f"CREATE DATABASE {db_ident}"))
                except Exception as exc:  # noqa: BLE001
                    log.warning("creating database %s failed", new_db, exc_info=True)
                    raise HTTPException(500, "ساخت پایگاه داده سیستم جدید ممکن نشد؛ دسترسی CREATEDB کاربر PostgreSQL یا SYSTEMS_ADMIN_DATABASE_URL را بررسی کنید") from exc
                try:
                    _grant_tenant_database_access(connection, admin_url, base, new_db)
                except Exception as exc:  # noqa: BLE001
                    log.exception("granting access to new database %s failed", new_db)
                    try:
                        _drop_postgres_database(connection, new_db)
                    except Exception:  # noqa: BLE001
                        log.warning("could not drop failed tenant database %s", new_db, exc_info=True)
                    raise HTTPException(500, "دسترسی کاربر برنامه به دیتابیس سیستم جدید تنظیم نشد؛ نقش PostgreSQL و SYSTEMS_ADMIN_DATABASE_URL را بررسی کنید") from exc
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("connecting to PostgreSQL for a new system failed")
            raise HTTPException(500, "اتصال به سرور PostgreSQL برای ساخت سیستم جدید برقرار نشد؛ SYSTEMS_ADMIN_DATABASE_URL و دسترسی شبکه را بررسی کنید") from exc
        finally:
            admin_engine.dispose()
        return base.set(database=new_db).render_as_string(hide_password=False)
    raise HTTPException(409, "این نوع پایگاه داده برای چند سیستم پشتیبانی نمی‌شود")


def _alembic_config(url: str):
    from alembic.config import Config
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    config.attributes["database_url"] = url
    return config


def _stamp_head(url: str) -> None:
    # A new tenant database has the full schema from create_all; without this stamp the next
    # API start would try to run every historical migration on tables that already exist.
    from alembic import command
    command.stamp(_alembic_config(url), "head")


def upgrade_tenant_databases() -> None:
    """Migrate every registered system database to the current Alembic head.

    Docker migrates the main database before the API starts; new systems are stamped at head.
    When a later release adds a migration, this brings the older tenant databases forward.
    """
    from alembic import command
    with SessionLocal() as db:
        rows = list(db.scalars(select(AppSystem).where(AppSystem.is_default.is_(False))))
    for row in rows:
        if not row.database_url:
            continue
        log.info("upgrading database of system %s", row.slug)
        command.upgrade(_alembic_config(row.database_url), "head")


def initialize_tenant_database(url: str, admin: dict) -> None:
    """Create every table in a fresh system database and add its first ADMIN account.

    PostgreSQL databases run the same Alembic migrations as the main database so their schema,
    indexes and audit triggers come from the production migration path. Local SQLite systems keep
    the faster create_all + schema guards path and are stamped at head.
    """
    from app.db.schema_guards import apply_development_guards
    backend = make_url(normalize_database_url(url)).get_backend_name()
    tenant_engine = make_engine(url)
    try:
        if backend == "postgresql":
            from alembic import command
            command.upgrade(_alembic_config(url), "head")
        else:
            Base.metadata.create_all(bind=tenant_engine)
            apply_development_guards(tenant_engine)
        factory = make_session_factory(tenant_engine)
        with factory() as db:
            user = User(id=admin["id"], username=admin["username"], password_hash=admin["password_hash"],
                        full_name=admin["full_name"], mobile=admin.get("mobile"), role="ADMIN", is_active=True,
                        user_code="U-0001", allowed_modules=admin.get("allowed_modules"))
            db.add(user)
            ensure_system_labels(db)
            db.commit()
    finally:
        tenant_engine.dispose()
    if backend != "postgresql":
        _stamp_head(url)


def cleanup_new_database(url: str) -> None:
    """Best-effort cleanup when provisioning a system fails before it is registered."""
    try:
        parsed = make_url(normalize_database_url(url))
        backend = parsed.get_backend_name()
        if backend == "sqlite" and parsed.database:
            Path(parsed.database).unlink(missing_ok=True)
            return
        if backend != "postgresql" or not parsed.database:
            return
        target_db = parsed.database
        base = make_url(normalize_database_url(settings.database_url))
        if target_db == (base.database or ""):
            log.warning("refusing to drop the main database %s", target_db)
            return
        candidates = []
        if settings.systems_admin_database_url:
            candidates.append(make_url(normalize_database_url(settings.systems_admin_database_url)))
        candidates.append(base)
        candidates.append(parsed.set(database="postgres"))
        for candidate in candidates:
            candidate_engine = create_engine(candidate, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
            try:
                with candidate_engine.connect() as connection:
                    _drop_postgres_database(connection, target_db)
                return
            except Exception:  # noqa: BLE001
                log.warning("cleanup could not drop database %s through %s", target_db, candidate.host, exc_info=True)
            finally:
                candidate_engine.dispose()
    except Exception:  # noqa: BLE001
        log.warning("cleanup of new system database failed", exc_info=True)
