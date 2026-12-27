"""0.6.24: shared API rate-limit counters and the heavy-export job queue."""
from alembic import op
import sqlalchemy as sa

revision = "0023_scale_infrastructure"
down_revision = "0022_global_username_uniqueness"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "api_rate_limits" not in tables:
        op.create_table(
            "api_rate_limits",
            sa.Column("bucket", sa.String(60), primary_key=True),
            sa.Column("key", sa.String(200), primary_key=True),
            sa.Column("window_id", sa.BigInteger(), nullable=False),
            sa.Column("hits", sa.Integer(), nullable=False, server_default="0"),
        )
        op.create_index("ix_api_rate_limits_window_id", "api_rate_limits", ["window_id"])
    if "export_jobs" not in tables:
        op.create_table(
            "export_jobs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("kind", sa.String(40), nullable=False, server_default="accounting_export"),
            sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column("payload", sa.Text(), nullable=False),
            sa.Column("idempotency_key", sa.String(100), nullable=True, unique=True),
            sa.Column("created_by", sa.String(36), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("result", sa.Text(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_export_jobs_status", "export_jobs", ["status"])
        op.create_index("ix_export_jobs_created_by", "export_jobs", ["created_by"])
        op.create_index("ix_export_jobs_created_at", "export_jobs", ["created_at"])


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "export_jobs" in tables:
        op.drop_table("export_jobs")
    if "api_rate_limits" in tables:
        op.drop_table("api_rate_limits")
