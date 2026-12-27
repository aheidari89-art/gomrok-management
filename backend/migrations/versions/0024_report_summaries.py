"""0.6.25: persistent precomputed report summaries shared by API workers."""
from alembic import op
import sqlalchemy as sa

revision = "0024_report_summaries"
down_revision = "0023_scale_infrastructure"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "report_summaries" not in tables:
        op.create_table(
            "report_summaries",
            sa.Column("cache_key", sa.String(128), primary_key=True),
            sa.Column("payload", sa.Text(), nullable=False),
            sa.Column("expires_epoch", sa.BigInteger(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_report_summaries_expires_epoch", "report_summaries", ["expires_epoch"])


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "report_summaries" in tables:
        op.drop_table("report_summaries")
