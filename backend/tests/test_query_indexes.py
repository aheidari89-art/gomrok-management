"""Checks for query indexes, the Alembic index migration and PostgreSQL pooling."""
from pathlib import Path

from sqlalchemy import create_engine, text

from app.db.base import Base
from app.db.schema_guards import NEW_QUERY_INDEXES, ensure_query_indexes
from app.db.session import make_engine
from app.models import Attachment, BankLine, Expense, Receipt, TruckCase

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _sqlite_indexes(connection, table: str) -> dict[str, list[str]]:
    rows = connection.execute(text(f"PRAGMA index_list('{table}')")).all()
    result = {}
    for row in rows:
        name = row[1]
        columns = [info[2] for info in connection.execute(text(f"PRAGMA index_info('{name}')")).all()]
        result[name] = columns
    return result


def _model_indexes(table) -> dict[str, list[str]]:
    return {index.name: [column.name for column in index.columns] for index in table.indexes}


def test_model_metadata_has_hot_query_indexes():
    assert _model_indexes(TruckCase.__table__)["ix_cases_created_entry"] == ["created_by", "entry_at"]
    assert _model_indexes(Expense.__table__)["ix_expenses_case_active_date"] == [
        "truck_case_id", "is_deleted", "occurred_at"]
    assert _model_indexes(Receipt.__table__)["ix_receipts_case_active_date"] == [
        "truck_case_id", "is_deleted", "occurred_at"]
    assert _model_indexes(BankLine.__table__)["ix_bank_lines_account_date"] == ["bank_account", "occurred_at"]
    assert "ix_expenses_updated_at" in _model_indexes(Expense.__table__)
    assert _model_indexes(Expense.__table__)["ix_expenses_deleted_updated"] == ["is_deleted", "updated_at"]
    assert "ix_receipts_updated_at" in _model_indexes(Receipt.__table__)
    assert _model_indexes(Receipt.__table__)["ix_receipts_deleted_updated"] == ["is_deleted", "updated_at"]
    assert "ix_cases_updated_at" in _model_indexes(TruckCase.__table__)
    assert "ix_attachments_uploaded_at" in _model_indexes(Attachment.__table__)


def test_fresh_sqlite_database_gets_query_indexes(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'fresh.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    try:
        with engine.connect() as connection:
            expenses = _sqlite_indexes(connection, "expenses")
            receipts = _sqlite_indexes(connection, "receipts")
            cases = _sqlite_indexes(connection, "truck_cases")
            bank_lines = _sqlite_indexes(connection, "bank_lines")
            attachments = _sqlite_indexes(connection, "attachments")
        assert expenses["ix_expenses_case_active_date"] == ["truck_case_id", "is_deleted", "occurred_at"]
        assert receipts["ix_receipts_case_active_date"] == ["truck_case_id", "is_deleted", "occurred_at"]
        assert cases["ix_cases_created_entry"] == ["created_by", "entry_at"]
        assert bank_lines["ix_bank_lines_account_date"] == ["bank_account", "occurred_at"]
        assert "ix_expenses_case_date" not in expenses and "ix_receipts_case_date" not in receipts
        assert "ix_expenses_updated_at" in expenses and "ix_receipts_updated_at" in receipts
        assert expenses["ix_expenses_deleted_updated"] == ["is_deleted", "updated_at"]
        assert receipts["ix_receipts_deleted_updated"] == ["is_deleted", "updated_at"]
        assert "ix_cases_updated_at" in cases and "ix_attachments_uploaded_at" in attachments
    finally:
        engine.dispose()


def test_existing_sqlite_database_guard_upgrades_old_indexes_idempotently(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'legacy.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for name, _table, _columns in NEW_QUERY_INDEXES:
            connection.execute(text(f"DROP INDEX IF EXISTS {name}"))
        for table, old_name in (("expenses", "ix_expenses_case_date"), ("receipts", "ix_receipts_case_date")):
            connection.execute(text(f"CREATE INDEX {old_name} ON {table} (truck_case_id, occurred_at)"))
    try:
        with engine.begin() as connection:
            ensure_query_indexes(connection)
            ensure_query_indexes(connection)
        with engine.connect() as connection:
            expenses = _sqlite_indexes(connection, "expenses")
            receipts = _sqlite_indexes(connection, "receipts")
            cases = _sqlite_indexes(connection, "truck_cases")
            bank_lines = _sqlite_indexes(connection, "bank_lines")
            attachments = _sqlite_indexes(connection, "attachments")
        assert expenses["ix_expenses_case_active_date"] == ["truck_case_id", "is_deleted", "occurred_at"]
        assert receipts["ix_receipts_case_active_date"] == ["truck_case_id", "is_deleted", "occurred_at"]
        assert cases["ix_cases_created_entry"] == ["created_by", "entry_at"]
        assert bank_lines["ix_bank_lines_account_date"] == ["bank_account", "occurred_at"]
        assert "ix_attachments_uploaded_at" in attachments
        assert "ix_expenses_case_date" not in expenses and "ix_receipts_case_date" not in receipts
    finally:
        engine.dispose()


def test_alembic_head_migration_adds_and_reverts_query_indexes(tmp_path):
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    database_url = f"sqlite:///{(tmp_path / 'migrated.sqlite3').as_posix()}"
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.attributes["database_url"] = database_url
    assert ScriptDirectory.from_config(config).get_current_head() == "0025_query_indexes"
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            expenses = _sqlite_indexes(connection, "expenses")
            receipts = _sqlite_indexes(connection, "receipts")
            cases = _sqlite_indexes(connection, "truck_cases")
            bank_lines = _sqlite_indexes(connection, "bank_lines")
            attachments = _sqlite_indexes(connection, "attachments")
        assert expenses["ix_expenses_case_active_date"] == ["truck_case_id", "is_deleted", "occurred_at"]
        assert receipts["ix_receipts_case_active_date"] == ["truck_case_id", "is_deleted", "occurred_at"]
        assert cases["ix_cases_created_entry"] == ["created_by", "entry_at"]
        assert bank_lines["ix_bank_lines_account_date"] == ["bank_account", "occurred_at"]
        assert "ix_attachments_uploaded_at" in attachments
    finally:
        engine.dispose()
    command.downgrade(config, "0024_report_summaries")
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            expenses = _sqlite_indexes(connection, "expenses")
            receipts = _sqlite_indexes(connection, "receipts")
            bank_lines = _sqlite_indexes(connection, "bank_lines")
        assert "ix_expenses_case_date" in expenses and "ix_expenses_case_active_date" not in expenses
        assert "ix_receipts_case_date" in receipts and "ix_receipts_case_active_date" not in receipts
        assert "ix_bank_lines_account_date" in bank_lines
    finally:
        engine.dispose()


def test_postgres_engine_uses_configured_connection_pool():
    from app.core.config import settings

    pg_engine = make_engine("postgresql+psycopg://gomrok:secret@127.0.0.1:5432/gomrok")
    try:
        assert pg_engine.dialect.name == "postgresql"
        assert pg_engine.pool.size() == max(1, int(settings.db_pool_size))
        assert pg_engine.pool._max_overflow == max(0, int(settings.db_max_overflow))
        assert pg_engine.pool._timeout == max(1, int(settings.db_pool_timeout))
        assert pg_engine.pool._recycle == max(60, int(settings.db_pool_recycle))
        assert pg_engine.pool._pre_ping is True
    finally:
        pg_engine.dispose()


def test_explain_query_plan_uses_new_composite_indexes(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'plan.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    try:
        with engine.connect() as connection:
            plan = " ".join(str(row) for row in connection.execute(text(
                "EXPLAIN QUERY PLAN SELECT id, amount_rial FROM expenses "
                "WHERE truck_case_id = 'case-1' AND is_deleted = 0 ORDER BY occurred_at")).all())
            bank_plan = " ".join(str(row) for row in connection.execute(text(
                "EXPLAIN QUERY PLAN SELECT id FROM bank_lines "
                "WHERE bank_account = 'acc-1' AND occurred_at >= '2026-01-01' ORDER BY occurred_at")).all())
            case_plan = " ".join(str(row) for row in connection.execute(text(
                "EXPLAIN QUERY PLAN SELECT id FROM truck_cases "
                "WHERE created_by = 'user-1' ORDER BY entry_at DESC LIMIT 100")).all())
            deleted_plan = " ".join(str(row) for row in connection.execute(text(
                "EXPLAIN QUERY PLAN SELECT id FROM expenses "
                "WHERE is_deleted = 1 AND updated_at >= '2026-01-01 00:00:00' ORDER BY id")).all())
        assert "ix_expenses_case_active_date" in plan
        assert "ix_bank_lines_account_date" in bank_plan
        assert "ix_cases_created_entry" in case_plan
        assert "ix_expenses_deleted_updated" in deleted_plan
    finally:
        engine.dispose()
