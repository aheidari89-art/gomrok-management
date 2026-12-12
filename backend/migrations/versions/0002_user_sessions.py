"""Add revocable device sessions for JWT access and rotating refresh tokens."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_user_sessions"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if "user_sessions" not in inspect(bind).get_table_names():
        op.create_table(
            "user_sessions",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("refresh_token_hash", sa.String(length=64), nullable=False, unique=True),
            sa.Column("device_id", sa.String(length=100), nullable=True),
            sa.Column("user_agent", sa.String(length=300), nullable=True),
            sa.Column("ip_address", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        )
    indexes = {x["name"] for x in inspect(bind).get_indexes("user_sessions")}
    if "ix_user_sessions_user_id" not in indexes:
        op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    if "ix_user_sessions_refresh_token_hash" not in indexes:
        op.create_index("ix_user_sessions_refresh_token_hash", "user_sessions", ["refresh_token_hash"], unique=True)
    if "ix_user_sessions_expires_at" not in indexes:
        op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"])
    if "ix_user_sessions_user_active" not in indexes:
        op.create_index("ix_user_sessions_user_active", "user_sessions", ["user_id", "revoked_at", "expires_at"])


def downgrade():
    bind = op.get_bind()
    if "user_sessions" in inspect(bind).get_table_names():
        op.drop_table("user_sessions")
