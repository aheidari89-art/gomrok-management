"""0.6.7: per-user saved global search filters."""
from alembic import op
import sqlalchemy as sa

revision = "0018_saved_search_filters"
down_revision = "0017_bank_reconciliation_groups"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if "saved_search_filters" in sa.inspect(bind).get_table_names():
        return
    op.create_table(
        "saved_search_filters",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("filters_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "name", name="uq_saved_search_filter_user_name"),
    )
    op.create_index("ix_saved_search_filters_user_id", "saved_search_filters", ["user_id"])


def downgrade():
    op.drop_table("saved_search_filters")
