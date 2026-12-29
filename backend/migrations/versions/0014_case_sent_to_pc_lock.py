"""0.6.3: store the sent-to-PC lock on the truck case itself."""
from alembic import op
from app.db.schema_guards import ensure_case_columns

revision = "0014_case_sent_to_pc_lock"
down_revision = "0013_batch_transfer_to_pc"
branch_labels = None
depends_on = None


def upgrade():
    ensure_case_columns(op.get_bind())


def downgrade():
    with op.batch_alter_table("truck_cases") as batch:
        batch.drop_column("sent_to_pc")
