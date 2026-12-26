"""0.6.2: link payment bank lines to the paid truck case for plate, owner and expense details."""
from alembic import op
from app.db.schema_guards import BANK_LINE_COLUMNS, ensure_bank_line_columns

revision = "0012_bank_line_case"
down_revision = "0011_batch_item_bank_account"
branch_labels = None
depends_on = None


def upgrade():
    ensure_bank_line_columns(op.get_bind())


def downgrade():
    with op.batch_alter_table("bank_lines") as batch:
        for name in BANK_LINE_COLUMNS:
            batch.drop_column(name)
