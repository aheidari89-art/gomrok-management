"""0.6.2: store the chosen payment bank account on each acknowledged batch item."""
from alembic import op
from app.db.schema_guards import BATCH_ITEM_COLUMNS, ensure_batch_item_columns

revision = "0011_batch_item_bank_account"
down_revision = "0010_banks_bank_lines"
branch_labels = None
depends_on = None


def upgrade():
    ensure_batch_item_columns(op.get_bind())


def downgrade():
    with op.batch_alter_table("export_batch_items") as batch:
        for name in BATCH_ITEM_COLUMNS:
            batch.drop_column(name)
