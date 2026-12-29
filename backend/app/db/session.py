from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from app.core.config import normalize_database_url, settings


def install_sqlite_pragmas(target_engine) -> None:
    """Per-connection SQLite settings for the local database file.

    busy_timeout makes a short lock wait instead of fail (the auto-backup thread reads while requests write).
    The default rollback journal is kept on purpose: the database stays ONE self-contained file that is always
    complete after a commit, so copying "gomrok-single.sqlite3" is a valid backup even though the desktop shell
    ends the service abruptly when the window closes. (WAL would leave recent data in a side file.)
    """
    @event.listens_for(target_engine, "connect")
    def _on_connect(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        try:
            # Keep the rollback journal explicitly: even a file previously switched to WAL
            # goes back to one self-contained file after the next connection opens.
            cursor.execute("PRAGMA journal_mode=DELETE")
            cursor.execute("PRAGMA busy_timeout=8000")
        finally:
            cursor.close()


def make_engine(database_url: str):
    database_url = normalize_database_url(database_url)
    is_sqlite = database_url.startswith("sqlite")
    if is_sqlite:
        target = create_engine(database_url, pool_pre_ping=True, connect_args={"check_same_thread": False})
        install_sqlite_pragmas(target)
    else:
        # Several uvicorn workers share the PostgreSQL server; each worker keeps a small pool.
        # Capacity rule: API_WORKERS * (DB_POOL_SIZE + DB_MAX_OVERFLOW) + worker pool +
        # maintenance connections must stay below POSTGRES_MAX_CONNECTIONS.
        target = create_engine(database_url, pool_pre_ping=True,
                               pool_size=max(1, int(settings.db_pool_size)),
                               max_overflow=max(0, int(settings.db_max_overflow)),
                               pool_timeout=max(1, int(settings.db_pool_timeout)),
                               pool_recycle=max(60, int(settings.db_pool_recycle)))
    return target


def make_session_factory(target_engine):
    return sessionmaker(bind=target_engine, autoflush=False, autocommit=False, expire_on_commit=False)


engine = make_engine(settings.database_url)
SessionLocal = make_session_factory(engine)


def get_db(request: Request):
    """Yield a session for the system selected by the access token (or X-System header before login)."""
    from app.services.tenancy import get_db_for_request
    yield from get_db_for_request(request)
