"""0.6.22: database error monitor with grouped error events and resolution state."""
from alembic import op
import sqlalchemy as sa

revision = "0019_error_monitor"
down_revision = "0018_saved_search_filters"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "error_groups" not in tables:
        op.create_table(
            "error_groups",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("fingerprint", sa.String(64), nullable=False),
            sa.Column("source", sa.String(20), nullable=False),
            sa.Column("message", sa.String(500), nullable=False),
            sa.Column("path", sa.String(300), nullable=False, server_default=""),
            sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("resolved_by", sa.String(36), nullable=True),
            sa.Column("resolution_note", sa.Text(), nullable=True),
            sa.Column("last_ref", sa.String(20), nullable=True),
            sa.Column("last_user", sa.String(80), nullable=True),
            sa.Column("last_user_id", sa.String(36), nullable=True),
            sa.Column("last_device_id", sa.String(100), nullable=True),
            sa.Column("last_app_version", sa.String(40), nullable=True),
            sa.Column("last_system_info", sa.String(300), nullable=True),
        )
        op.create_index("ix_error_groups_fingerprint", "error_groups", ["fingerprint"], unique=True)
        for column in ("source", "first_seen_at", "last_seen_at", "resolved_at", "last_ref", "last_user",
                       "last_device_id", "last_app_version"):
            op.create_index(f"ix_error_groups_{column}", "error_groups", [column])
    if "error_events" not in tables:
        op.create_table(
            "error_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("ref", sa.String(20), nullable=False),
            sa.Column("group_id", sa.String(36), sa.ForeignKey("error_groups.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source", sa.String(20), nullable=False),
            sa.Column("message", sa.String(500), nullable=False),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("path", sa.String(300), nullable=False, server_default=""),
            sa.Column("method", sa.String(10), nullable=True),
            sa.Column("status_code", sa.Integer(), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("user_id", sa.String(36), nullable=True),
            sa.Column("username", sa.String(80), nullable=True),
            sa.Column("system_info", sa.String(300), nullable=True),
            sa.Column("device_id", sa.String(100), nullable=True),
            sa.Column("app_version", sa.String(40), nullable=True),
            sa.Column("user_agent", sa.String(300), nullable=True),
            sa.Column("sync_info", sa.Text(), nullable=True),
            sa.Column("context_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_error_events_ref", "error_events", ["ref"], unique=True)
        for column in ("group_id", "source", "user_id", "username", "device_id", "app_version", "created_at"):
            op.create_index(f"ix_error_events_{column}", "error_events", [column])


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "error_events" in tables:
        op.drop_table("error_events")
    if "error_groups" in tables:
        op.drop_table("error_groups")
