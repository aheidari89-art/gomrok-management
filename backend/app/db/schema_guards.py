"""Schema guards shared by Alembic migrations and the desktop (create_all) start-up.

The desktop build runs with ENVIRONMENT=development and uses create_all instead of
Alembic, so anything a migration adds beyond the ORM metadata (triggers, constraint
changes on existing databases) must also be applied here, idempotently.
"""
import logging

from sqlalchemy import inspect, text

log = logging.getLogger("gomrok")

GLOBAL_USERNAME_INDEX = "uq_system_memberships_username_global"
GLOBAL_USERNAME_CI_INDEX = "uq_system_memberships_username_ci"
DEFAULT_SYSTEM_ID = "00000000-0000-0000-0000-000000000001"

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


def cleanup_duplicate_memberships(connection) -> int:
    """Keep the oldest membership for each case-insensitive username and normalize stored usernames.

    A duplicate membership is the same username (after trim/lower) in more than one system.
    The oldest row keeps the username; the default system and row id break timestamp ties.
    """
    insp = inspect(connection)
    tables = set(insp.get_table_names())
    if "system_memberships" not in tables:
        return 0
    default_id = None
    if "systems" in tables:
        default_id = connection.execute(text(
            "SELECT id FROM systems WHERE is_default = :flag LIMIT 1"), {"flag": True}).scalar()
    rows = connection.execute(text(
        "SELECT id, system_id, username, created_at FROM system_memberships"
    )).mappings().all()
    if not rows:
        return 0

    def priority(row):
        created = row["created_at"]
        return ((row["username"] or "").strip().lower(), str(created) if created is not None else "",
                0 if default_id and row["system_id"] == default_id else 1, str(row["id"]))

    keep: dict[str, dict] = {}
    duplicates: list[str] = []
    for row in sorted(rows, key=priority):
        key = (row["username"] or "").strip().lower()
        if key in keep:
            duplicates.append(row["id"])
        else:
            keep[key] = row
    for row_id in duplicates:
        connection.execute(text("DELETE FROM system_memberships WHERE id = :id"), {"id": row_id})
    for key, row in keep.items():
        if (row["username"] or "") != key:
            connection.execute(text("UPDATE system_memberships SET username = :username WHERE id = :id"),
                               {"username": key, "id": row["id"]})
    if duplicates:
        log.warning("removed %d duplicate system membership row(s)", len(duplicates))
    return len(duplicates)


NEW_QUERY_INDEXES = (
    ("ix_cases_created_entry", "truck_cases", ("created_by", "entry_at")),
    ("ix_cases_updated_at", "truck_cases", ("updated_at",)),
    ("ix_expenses_case_active_date", "expenses", ("truck_case_id", "is_deleted", "occurred_at")),
    ("ix_expenses_updated_at", "expenses", ("updated_at",)),
    ("ix_expenses_deleted_updated", "expenses", ("is_deleted", "updated_at")),
    ("ix_receipts_case_active_date", "receipts", ("truck_case_id", "is_deleted", "occurred_at")),
    ("ix_receipts_updated_at", "receipts", ("updated_at",)),
    ("ix_receipts_deleted_updated", "receipts", ("is_deleted", "updated_at")),
    ("ix_attachments_uploaded_at", "attachments", ("uploaded_at",)),
)
QUERY_INDEXES = NEW_QUERY_INDEXES + (
    ("ix_bank_lines_account_date", "bank_lines", ("bank_account", "occurred_at")),
)
REPLACED_QUERY_INDEXES = (
    ("ix_expenses_case_date", "expenses"),
    ("ix_receipts_case_date", "receipts"),
)


def ensure_query_indexes(connection) -> None:
    """Create the composite/date indexes idempotently for create_all (desktop) databases.

    Existing SQLite files are not altered by create_all, so missing indexes are added here.
    The old two-column case/date indexes are dropped after their wider replacement exists.
    """
    insp = inspect(connection)
    tables = set(insp.get_table_names())
    for name, table, columns in QUERY_INDEXES:
        if table not in tables:
            continue
        existing_columns = {column["name"] for column in insp.get_columns(table)}
        if not set(columns) <= existing_columns:
            continue
        cols = ", ".join(columns)
        connection.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})"))
    for old_name, table in REPLACED_QUERY_INDEXES:
        if table not in tables:
            continue
        existing_columns = {column["name"] for column in insp.get_columns(table)}
        required = {"truck_case_id", "is_deleted", "occurred_at"}
        if not required <= existing_columns:
            continue
        connection.execute(text(f"DROP INDEX IF EXISTS {old_name}"))


def ensure_global_username_uniqueness(connection) -> int:
    """Enforce one membership per username in the database across all systems (case-insensitive)."""
    insp = inspect(connection)
    if "system_memberships" not in insp.get_table_names():
        return 0
    removed = cleanup_duplicate_memberships(connection)
    connection.execute(text(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {GLOBAL_USERNAME_INDEX} ON system_memberships (username)"))
    connection.execute(text(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {GLOBAL_USERNAME_CI_INDEX} ON system_memberships (lower(username))"))
    return removed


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
    with engine.begin() as connection:
        ensure_query_indexes(connection)
    with engine.begin() as connection:
        ensure_global_username_uniqueness(connection)
