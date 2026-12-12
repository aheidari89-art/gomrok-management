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


_is_sqlite = settings.database_url.startswith("sqlite")
connect_args = {"check_same_thread": False} if _is_sqlite else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=connect_args)
if _is_sqlite:
    install_sqlite_pragmas(engine)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
