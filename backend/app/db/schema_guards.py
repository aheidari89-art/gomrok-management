"""Schema guards shared by Alembic migrations and the desktop (create_all) start-up.

The desktop build runs with ENVIRONMENT=development and uses create_all instead of
Alembic, so anything a migration adds beyond the ORM metadata (triggers, constraint
changes on existing databases) must also be applied here, idempotently.
"""
from sqlalchemy import inspect, text

OLD_ATTACHMENT_UNIQUE = "uq_attachment_case_checksum"
NEW_ATTACHMENT_UNIQUE = "uq_attachment_case_expense_checksum"
OLD_RECONCILIATION_LINE_UNIQUE = "uq_bank_reconciliations_line"
RECONCILIATION_LINE_INDEX = "ix_bank_reconciliations_line"


def attachment_unique_names(bind) -> set[str]:
    insp = inspect(bind)
    if "attachments" not in insp.get_table_names():
        return set()
    names = {u["name"] for u in insp.get_unique_constraints("attachments") if u.get("name")}
    names |= {i["name"] for i in insp.get_indexes("attachments") if i.get("unique") and i.get("name")}
    return names


def upgrade_attachment_unique(op, bind) -> None:
    names = attachment_unique_names(bind)
    if not names and "attachments" not in inspect(bind).get_table_names():
        return
    if OLD_ATTACHMENT_UNIQUE not in names and NEW_ATTACHMENT_UNIQUE in names:
        return
    with op.batch_alter_table("attachments") as batch:
        if OLD_ATTACHMENT_UNIQUE in names:
            batch.drop_constraint(OLD_ATTACHMENT_UNIQUE, type_="unique")
        if NEW_ATTACHMENT_UNIQUE not in names:
            batch.create_unique_constraint(NEW_ATTACHMENT_UNIQUE, ["truck_case_id", "expense_id", "checksum"])


def bank_reconciliation_names(bind) -> tuple[set[str], set[str]]:
    insp = inspect(bind)
    if "bank_reconciliations" not in insp.get_table_names():
        return set(), set()
    indexes = {i["name"] for i in insp.get_indexes("bank_reconciliations") if i.get("name")}
    uniques = {u["name"] for u in insp.get_unique_constraints("bank_reconciliations") if u.get("name")}
    uniques |= {i["name"] for i in insp.get_indexes("bank_reconciliations") if i.get("unique") and i.get("name")}
    return uniques, indexes


def upgrade_bank_reconciliation_unique(op, bind) -> None:
    """Allow several expenses on one bank line while each expense stays linked only once."""
    uniques, indexes = bank_reconciliation_names(bind)
    if not uniques and not indexes:
        return
    if OLD_RECONCILIATION_LINE_UNIQUE not in uniques and RECONCILIATION_LINE_INDEX in indexes:
        return
    with op.batch_alter_table("bank_reconciliations") as batch:
        if OLD_RECONCILIATION_LINE_UNIQUE in uniques:
            batch.drop_constraint(OLD_RECONCILIATION_LINE_UNIQUE, type_="unique")
        if RECONCILIATION_LINE_INDEX not in indexes:
            batch.create_index(RECONCILIATION_LINE_INDEX, ["bank_line_id"])


def ensure_audit_append_only(connection) -> None:
    dialect = connection.dialect.name
    if dialect == "sqlite":
        connection.execute(text("CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update BEFORE UPDATE ON audit_logs "
                                "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END"))
        connection.execute(text("CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete BEFORE DELETE ON audit_logs "
                                "BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END"))
    elif dialect == "postgresql":
        connection.execute(text("""
        CREATE OR REPLACE FUNCTION gomrok_reject_audit_mutation() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END;
        $$ LANGUAGE plpgsql;"""))
        connection.execute(text("DROP TRIGGER IF EXISTS trg_audit_logs_no_update ON audit_logs"))
        connection.execute(text("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete ON audit_logs"))
        connection.execute(text("CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs "
                                "FOR EACH ROW EXECUTE FUNCTION gomrok_reject_audit_mutation()"))
        connection.execute(text("CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs "
                                "FOR EACH ROW EXECUTE FUNCTION gomrok_reject_audit_mutation()"))


USER_COLUMNS = {"user_code": "VARCHAR(20)", "allowed_modules": "TEXT"}


def ensure_user_columns(connection) -> None:
    """create_all never adds columns to an existing table; add the 0.3.7 user columns."""
    insp = inspect(connection)
    if "users" not in insp.get_table_names():
        return
    present = {c["name"] for c in insp.get_columns("users")}
    for name, ddl in USER_COLUMNS.items():
        if name not in present:
            connection.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))
    connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_user_code ON users (user_code)"))


BATCH_COLUMNS = {"recipient_id": "VARCHAR(36)", "tags": "TEXT", "acknowledged_by": "VARCHAR(36)",
                 "transferred_at": "DATETIME", "transferred_by": "VARCHAR(36)",
                 "pc_acknowledged_at": "DATETIME", "pc_acknowledged_by": "VARCHAR(36)"}


def _ddl_type(connection, ddl: str) -> str:
    """Translate SQLite-style raw DDL types to the connected database dialect."""
    if connection.dialect.name == "postgresql" and ddl.upper() == "DATETIME":
        return "TIMESTAMP WITH TIME ZONE"
    return ddl


def ensure_batch_columns(connection) -> None:
    """Add the 0.5.0 accounting-inbox columns to an existing export_batches table."""
    insp = inspect(connection)
    if "export_batches" not in insp.get_table_names():
        return
    present = {c["name"] for c in insp.get_columns("export_batches")}
    for name, ddl in BATCH_COLUMNS.items():
        if name not in present:
            connection.execute(text(f"ALTER TABLE export_batches ADD COLUMN {name} {_ddl_type(connection, ddl)}"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS ix_export_batches_recipient_id ON export_batches (recipient_id)"))


CASE_COLUMNS = {"cargo_type": "VARCHAR(80)", "sent_to_pc": "BOOLEAN NOT NULL DEFAULT FALSE"}
EXPENSE_COLUMNS = {"amount_usd": "NUMERIC(18, 2)", "exchange_rate": "NUMERIC(18, 2)", "bank_account": "VARCHAR(80)"}
BATCH_ITEM_COLUMNS = {"bank_account": "VARCHAR(120)"}
BANK_LINE_COLUMNS = {"truck_case_id": "VARCHAR(36)"}


def _ensure_columns(connection, table: str, columns: dict[str, str]) -> None:
    insp = inspect(connection)
    if table not in insp.get_table_names():
        return
    present = {c["name"] for c in insp.get_columns(table)}
    for name, ddl in columns.items():
        if name not in present:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {_ddl_type(connection, ddl)}"))


def ensure_case_columns(connection) -> None:
    """Add newer truck_cases columns (cargo type, sent-to-PC lock) to an existing database."""
    _ensure_columns(connection, "truck_cases", CASE_COLUMNS)


def ensure_accounting_columns(connection) -> None:
    """Add the 0.6.2 cargo, dollar and bank-account columns to an existing database."""
    ensure_case_columns(connection)
    _ensure_columns(connection, "expenses", EXPENSE_COLUMNS)


def ensure_batch_item_columns(connection) -> None:
    """Add the chosen payment bank account column to existing export batch items."""
    _ensure_columns(connection, "export_batch_items", BATCH_ITEM_COLUMNS)


def ensure_bank_line_columns(connection) -> None:
    """Add the truck case link column to existing bank statement lines."""
    _ensure_columns(connection, "bank_lines", BANK_LINE_COLUMNS)


def backfill_user_codes(connection) -> None:
    rows = connection.execute(text("SELECT id, user_code FROM users ORDER BY created_at")).fetchall()
    used = {r[1] for r in rows if r[1]}
    n = 0
    for user_id, code in rows:
        if code:
            continue
        while True:
            n += 1
            candidate = f"U-{n:04d}"
            if candidate not in used:
                break
        used.add(candidate)
        connection.execute(text("UPDATE users SET user_code = :c WHERE id = :i"), {"c": candidate, "i": user_id})


def ensure_followup_schema(connection) -> None:
    """Move the short-lived split case/owner follow-up tables into the unified table."""
    insp = inspect(connection)
    tables = set(insp.get_table_names())
    if "receivable_followups" not in tables:
        return
    if "target_type" in {c["name"] for c in insp.get_columns("receivable_followups")}:
        return
    from app.models import ReceivableFollowUp
    fields = "status, promise_date_jalali, reminder, updated_by, updated_at"
    has_owner = "owner_followups" in tables
    connection.execute(text("ALTER TABLE receivable_followups RENAME TO receivable_followups_old"))
    if has_owner:
        connection.execute(text("ALTER TABLE owner_followups RENAME TO owner_followups_old"))
    ReceivableFollowUp.__table__.create(bind=connection)
    connection.execute(text(f"INSERT INTO receivable_followups (target_type, target_key, {fields}) "
                            f"SELECT 'CASE', truck_case_id, {fields} FROM receivable_followups_old"))
    if has_owner:
        connection.execute(text(f"INSERT INTO receivable_followups (target_type, target_key, {fields}) "
                                f"SELECT 'OWNER', owner_key, {fields} FROM owner_followups_old"))
        connection.execute(text("DROP TABLE owner_followups_old"))
    connection.execute(text("DROP TABLE receivable_followups_old"))


def apply_development_guards(engine) -> None:
    """Bring a create_all database (desktop) up to the guarantees Alembic gives production."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with engine.begin() as connection:
        upgrade_attachment_unique(Operations(MigrationContext.configure(connection)), connection)
    with engine.begin() as connection:
        upgrade_bank_reconciliation_unique(Operations(MigrationContext.configure(connection)), connection)
    with engine.begin() as connection:
        ensure_followup_schema(connection)
    with engine.begin() as connection:
        ensure_audit_append_only(connection)
    with engine.begin() as connection:
        ensure_user_columns(connection)
        backfill_user_codes(connection)
    with engine.begin() as connection:
        ensure_batch_columns(connection)
        ensure_batch_item_columns(connection)
        ensure_bank_line_columns(connection)
        ensure_accounting_columns(connection)
        ensure_case_columns(connection)
