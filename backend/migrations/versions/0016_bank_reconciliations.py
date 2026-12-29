"""0.6.5: persist bank statement reconciliation links to expenses."""
from alembic import op
import sqlalchemy as sa

revision = "0016_bank_reconciliations"
down_revision = "0015_receivable_followups"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if "bank_reconciliations" in sa.inspect(bind).get_table_names():
        return
    op.create_table(
        "bank_reconciliations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("bank_line_id", sa.String(36), sa.ForeignKey("bank_lines.id"), nullable=False),
        sa.Column("expense_id", sa.String(36), sa.ForeignKey("expenses.id"), nullable=False),
        sa.Column("match_type", sa.String(10), nullable=False, server_default="AUTO"),
        sa.Column("matched_by", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("bank_line_id", name="uq_bank_reconciliations_line"),
        sa.UniqueConstraint("expense_id", name="uq_bank_reconciliations_expense"),
    )


def downgrade():
    op.drop_table("bank_reconciliations")
