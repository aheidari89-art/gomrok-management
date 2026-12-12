"""0.5.0: accountant inbox (batch recipient + tags) and case deletion requests."""
from alembic import op
import sqlalchemy as sa
from app.db.schema_guards import ensure_batch_columns

revision = "0008_accounting_inbox"
down_revision = "0007_users_modules_settings"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    ensure_batch_columns(bind)
    if "case_deletion_requests" not in sa.inspect(bind).get_table_names():
        op.create_table("case_deletion_requests",
                        sa.Column("id", sa.String(36), primary_key=True),
                        sa.Column("truck_case_id", sa.String(36), nullable=False, index=True),
                        sa.Column("case_number", sa.String(40), nullable=False),
                        sa.Column("tractor_plate", sa.String(32), nullable=False),
                        sa.Column("batch_id", sa.String(36), nullable=True),
                        sa.Column("requested_by", sa.String(36), nullable=False, index=True),
                        sa.Column("reason", sa.Text(), nullable=False),
                        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING", index=True),
                        sa.Column("decided_by", sa.String(36), nullable=True),
                        sa.Column("decision_note", sa.Text(), nullable=True),
                        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
                        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_table("case_deletion_requests")
