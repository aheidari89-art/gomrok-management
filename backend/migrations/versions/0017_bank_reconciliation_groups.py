"""0.6.6: allow one withdrawal bank line to cover several expenses of one case."""
from alembic import op

from app.db.schema_guards import (RECONCILIATION_LINE_INDEX, OLD_RECONCILIATION_LINE_UNIQUE,
                                  bank_reconciliation_names, upgrade_bank_reconciliation_unique)

revision = "0017_bank_reconciliation_groups"
down_revision = "0016_bank_reconciliations"
branch_labels = None
depends_on = None


def upgrade():
    upgrade_bank_reconciliation_unique(op, op.get_bind())


def downgrade():
    uniques, indexes = bank_reconciliation_names(op.get_bind())
    with op.batch_alter_table("bank_reconciliations") as batch:
        if RECONCILIATION_LINE_INDEX in indexes:
            batch.drop_index(RECONCILIATION_LINE_INDEX)
        if OLD_RECONCILIATION_LINE_UNIQUE not in uniques:
            batch.create_unique_constraint(OLD_RECONCILIATION_LINE_UNIQUE, ["bank_line_id"])
