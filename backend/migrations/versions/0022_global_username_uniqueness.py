"""Enforce one case-insensitive username across all systems and remove duplicate memberships."""
from alembic import op
import sqlalchemy as sa

from app.db.schema_guards import (GLOBAL_USERNAME_CI_INDEX, GLOBAL_USERNAME_INDEX,
                                  ensure_global_username_uniqueness)

revision = "0022_global_username_uniqueness"
down_revision = "0021_system_labels"
branch_labels = None
depends_on = None


def upgrade():
    ensure_global_username_uniqueness(op.get_bind())


def downgrade():
    bind = op.get_bind()
    if "system_memberships" in set(sa.inspect(bind).get_table_names()):
        bind.execute(sa.text(f"DROP INDEX IF EXISTS {GLOBAL_USERNAME_INDEX}"))
        bind.execute(sa.text(f"DROP INDEX IF EXISTS {GLOBAL_USERNAME_CI_INDEX}"))
