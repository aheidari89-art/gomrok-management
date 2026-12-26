"""0.6.23: multi-system registry and user memberships (separate database per system)."""
from alembic import op
import sqlalchemy as sa

revision = "0020_multi_system"
down_revision = "0019_error_monitor"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "systems" not in tables:
        op.create_table(
            "systems",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("slug", sa.String(40), nullable=False),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("database_url", sa.Text(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_systems_slug", "systems", ["slug"], unique=True)
    if "system_memberships" not in tables:
        op.create_table(
            "system_memberships",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("system_id", sa.String(36), sa.ForeignKey("systems.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(36), nullable=False),
            sa.Column("username", sa.String(80), nullable=False),
            sa.Column("full_name", sa.String(160), nullable=False),
            sa.Column("role", sa.String(30), nullable=False, server_default="RECORDER"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("system_id", "user_id", name="uq_system_memberships_user"),
            sa.UniqueConstraint("system_id", "username", name="uq_system_memberships_username"),
        )
        op.create_index("ix_system_memberships_system_id", "system_memberships", ["system_id"])
        op.create_index("ix_system_memberships_system", "system_memberships", ["system_id"])
        op.create_index("ix_system_memberships_user_id", "system_memberships", ["user_id"])


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "system_memberships" in tables:
        op.drop_table("system_memberships")
    if "systems" in tables:
        op.drop_table("systems")
