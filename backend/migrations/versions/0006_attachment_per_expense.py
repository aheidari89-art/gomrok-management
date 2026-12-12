"""Allow the same document (checksum) to back several expenses of one case.

The old unique (truck_case_id, checksum) made a shared receipt impossible: the second
expense got 409 and a case whose expenses all require a document could never become
READY_FOR_ACCOUNTING. The new key is (truck_case_id, expense_id, checksum).
"""
from alembic import op
from app.db.schema_guards import (upgrade_attachment_unique, attachment_unique_names,
                                  OLD_ATTACHMENT_UNIQUE, NEW_ATTACHMENT_UNIQUE)

revision = "0006_attachment_per_expense"
down_revision = "0005_expense_idempotency_payload"
branch_labels = None
depends_on = None


def upgrade():
    upgrade_attachment_unique(op, op.get_bind())


def downgrade():
    names = attachment_unique_names(op.get_bind())
    with op.batch_alter_table("attachments") as batch:
        if NEW_ATTACHMENT_UNIQUE in names:
            batch.drop_constraint(NEW_ATTACHMENT_UNIQUE, type_="unique")
        if OLD_ATTACHMENT_UNIQUE not in names:
            batch.create_unique_constraint(OLD_ATTACHMENT_UNIQUE, ["truck_case_id", "checksum"])
