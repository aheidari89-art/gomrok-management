"""0.3.7: user_code + allowed_modules on users, app_settings table."""
from alembic import op
import sqlalchemy as sa
from app.db.schema_guards import ensure_user_columns, backfill_user_codes

revision = "0007_users_modules_settings"
down_revision = "0006_attachment_per_expense"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    ensure_user_columns(bind)
    backfill_user_codes(bind)
    if "app_settings" not in sa.inspect(bind).get_table_names():
        op.create_table("app_settings",
                        sa.Column("key", sa.String(80), primary_key=True),
                        sa.Column("value", sa.Text(), nullable=False),
                        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_table("app_settings")
    op.drop_index("uq_users_user_code", table_name="users")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("allowed_modules")
        batch.drop_column("user_code")
