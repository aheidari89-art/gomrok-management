"""0.6.2: bank accounts, bank statement lines, cargo type and dollar/bank fields on expenses."""
from alembic import op
import sqlalchemy as sa
from app.db.schema_guards import CASE_COLUMNS, EXPENSE_COLUMNS, ensure_accounting_columns

revision = "0010_banks_bank_lines"
down_revision = "0009_receipts"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    ensure_accounting_columns(bind)
    tables = sa.inspect(bind).get_table_names()
    if "banks" not in tables:
        op.create_table(
            "banks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("bank_name", sa.String(120), nullable=False),
            sa.Column("account_title", sa.String(120), nullable=False),
            sa.Column("account_number", sa.String(60), nullable=True),
            sa.Column("sheba", sa.String(40), nullable=True),
            sa.Column("card_number", sa.String(30), nullable=True),
            sa.Column("account_type", sa.String(40), nullable=True),
            sa.Column("holder_name", sa.String(160), nullable=True),
            sa.Column("branch", sa.String(120), nullable=True),
            sa.Column("opened_date_jalali", sa.String(10), nullable=True),
            sa.Column("opening_balance_rial", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("opening_balance_usd", sa.Numeric(18, 2), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("account_title", name="uq_banks_account_title"),
        )
        op.create_index("ix_banks_account_title", "banks", ["account_title"])
    if "bank_lines" not in tables:
        op.create_table(
            "bank_lines",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("bank_account", sa.String(120), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("reference", sa.String(80), nullable=True),
            sa.Column("debit_rial", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("credit_rial", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("title", sa.String(160), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        )
        op.create_index("ix_bank_lines_occurred_at", "bank_lines", ["occurred_at"])
        op.create_index("ix_bank_lines_account_date", "bank_lines", ["bank_account", "occurred_at"])


def downgrade():
    op.drop_table("bank_lines")
    op.drop_table("banks")
    with op.batch_alter_table("expenses") as batch:
        for name in EXPENSE_COLUMNS:
            batch.drop_column(name)
    with op.batch_alter_table("truck_cases") as batch:
        for name in CASE_COLUMNS:
            batch.drop_column(name)
