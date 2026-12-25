"""Schema guards shared by Alembic migrations and the desktop (create_all) start-up.

The desktop build runs with ENVIRONMENT=development and uses create_all instead of
Alembic, so anything a migration adds beyond the ORM metadata (triggers, constraint
changes on existing databases) must also be applied here, idempotently.
"""
from sqlalchemy import inspect, text

OLD_ATTACHMENT_UNIQUE = "uq_attachment_case_checksum"
NEW_ATTACHMENT_UNIQUE = "uq_attachment_case_expense_checksum"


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


BATCH_COLUMNS = {"recipient_id": "VARCHAR(36)", "tags": "TEXT"}


def ensure_batch_columns(connection) -> None:
    """Add the 0.5.0 accounting-inbox columns to an existing export_batches table."""
    insp = inspect(connection)
    if "export_batches" not in insp.get_table_names():
        return
    present = {c["name"] for c in insp.get_columns("export_batches")}
    for name, ddl in BATCH_COLUMNS.items():
        if name not in present:
            connection.execute(text(f"ALTER TABLE export_batches ADD COLUMN {name} {ddl}"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS ix_export_batches_recipient_id ON export_batches (recipient_id)"))


CASE_COLUMNS = {"cargo_type": "VARCHAR(80)"}
EXPENSE_COLUMNS = {"amount_usd": "NUMERIC(18, 2)", "exchange_rate": "NUMERIC(18, 2)", "bank_account": "VARCHAR(80)"}
BATCH_ITEM_COLUMNS = {"bank_account": "VARCHAR(120)"}


def _ensure_columns(connection, table: str, columns: dict[str, str]) -> None:
    insp = inspect(connection)
    if table not in insp.get_table_names():
        return
    present = {c["name"] for c in insp.get_columns(table)}
    for name, ddl in columns.items():
        if name not in present:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def ensure_accounting_columns(connection) -> None:
    """Add the 0.6.2 cargo, dollar and bank-account columns to an existing database."""
    _ensure_columns(connection, "truck_cases", CASE_COLUMNS)
    _ensure_columns(connection, "expenses", EXPENSE_COLUMNS)


def ensure_batch_item_columns(connection) -> None:
    """Add the chosen payment bank account column to existing export batch items."""
    _ensure_columns(connection, "export_batch_items", BATCH_ITEM_COLUMNS)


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


def apply_development_guards(engine) -> None:
    """Bring a create_all database (desktop) up to the guarantees Alembic gives production."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with engine.begin() as connection:
        upgrade_attachment_unique(Operations(MigrationContext.configure(connection)), connection)
    with engine.begin() as connection:
        ensure_audit_append_only(connection)
    with engine.begin() as connection:
        ensure_user_columns(connection)
        backfill_user_codes(connection)
    with engine.begin() as connection:
        ensure_batch_columns(connection)
        ensure_batch_item_columns(connection)
        ensure_accounting_columns(connection)
