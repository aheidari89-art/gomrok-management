"""0.6.3: track sending acknowledged batches to the desktop user and their acknowledgement."""
from alembic import op
from app.db.schema_guards import BATCH_COLUMNS, ensure_batch_columns

revision = "0013_batch_transfer_to_pc"
down_revision = "0012_bank_line_case"
branch_labels = None
depends_on = None

NEW_COLUMNS = ("acknowledged_by", "transferred_at", "transferred_by",
               "pc_acknowledged_at", "pc_acknowledged_by")


def upgrade():
    ensure_batch_columns(op.get_bind())


def downgrade():
    with op.batch_alter_table("export_batches") as batch:
        for name in NEW_COLUMNS:
            batch.drop_column(name)
