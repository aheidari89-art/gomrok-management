from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from app.core.config import settings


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
            cursor.execute("PRAGMA busy_timeout=8000")
        finally:
            cursor.close()


def make_engine(database_url: str):
    is_sqlite = database_url.startswith("sqlite")
    connect_args = {"check_same_thread": False} if is_sqlite else {}
    target = create_engine(database_url, pool_pre_ping=True, connect_args=connect_args)
    if is_sqlite:
        install_sqlite_pragmas(target)
    return target


def make_session_factory(target_engine):
    return sessionmaker(bind=target_engine, autoflush=False, autocommit=False, expire_on_commit=False)


engine = make_engine(settings.database_url)
SessionLocal = make_session_factory(engine)


def get_db(request: Request):
    """Yield a session for the system selected by the access token (or X-System header before login)."""
    from app.services.tenancy import get_db_for_request
    yield from get_db_for_request(request)
