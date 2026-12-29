"""0.6.4: unified collection follow-up table for cases and cargo owners."""
from alembic import op
import sqlalchemy as sa

revision = "0015_receivable_followups"
down_revision = "0014_case_sent_to_pc_lock"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if "receivable_followups" in sa.inspect(bind).get_table_names():
        return
    op.create_table(
        "receivable_followups",
        sa.Column("target_type", sa.String(10), primary_key=True),
        sa.Column("target_key", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="NEW"),
        sa.Column("promise_date_jalali", sa.String(10), nullable=True),
        sa.Column("reminder", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("receivable_followups")
