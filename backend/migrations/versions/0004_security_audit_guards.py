"""Persist login throttles and make audit rows append-only at database level."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0004_security_audit_guards"
down_revision = "0003_export_archives"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if "login_throttles" not in inspect(bind).get_table_names():
        op.create_table(
            "login_throttles",
            sa.Column("key_hash", sa.String(length=64), primary_key=True),
            sa.Column("failures", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    dialect = bind.dialect.name
    if dialect == "postgresql":
        op.execute("""
        CREATE OR REPLACE FUNCTION gomrok_reject_audit_mutation() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'audit_logs is append-only'; END;
        $$ LANGUAGE plpgsql;
        """)
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update ON audit_logs")
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete ON audit_logs")
        op.execute("CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs FOR EACH ROW EXECUTE FUNCTION gomrok_reject_audit_mutation()")
        op.execute("CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs FOR EACH ROW EXECUTE FUNCTION gomrok_reject_audit_mutation()")
    elif dialect == "sqlite":
        op.execute("CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update BEFORE UPDATE ON audit_logs BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END")
        op.execute("CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete BEFORE DELETE ON audit_logs BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END")


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update ON audit_logs")
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete ON audit_logs")
        op.execute("DROP FUNCTION IF EXISTS gomrok_reject_audit_mutation()")
    elif bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update")
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete")
    if "login_throttles" in inspect(bind).get_table_names():
        op.drop_table("login_throttles")
