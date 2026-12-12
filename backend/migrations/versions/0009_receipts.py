"""0.6.2: receipts (case payments) so the accounting export can fill the Receipts sheet."""
from alembic import op
import sqlalchemy as sa

revision = "0009_receipts"
down_revision = "0008_accounting_inbox"
branch_labels = None
depends_on = None


def upgrade():
    if "receipts" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("client_uuid", sa.String(36), nullable=False),
        sa.Column("client_payload_hash", sa.String(64), nullable=True),
        sa.Column("truck_case_id", sa.String(36), sa.ForeignKey("truck_cases.id"), nullable=False),
        sa.Column("amount_rial", sa.BigInteger(), nullable=False),
        sa.Column("amount_usd", sa.Numeric(18, 2), nullable=True),
        sa.Column("receipt_type", sa.String(30), nullable=False),
        sa.Column("bank_account", sa.String(80), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("client_uuid", name="uq_receipts_client_uuid"),
    )
    op.create_index("ix_receipts_truck_case_id", "receipts", ["truck_case_id"])
    op.create_index("ix_receipts_occurred_at", "receipts", ["occurred_at"])
    op.create_index("ix_receipts_case_date", "receipts", ["truck_case_id", "occurred_at"])


def downgrade():
    op.drop_table("receipts")
