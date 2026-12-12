"""Persist generated accounting archives and idempotency key."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0003_export_archives"
down_revision = "0002_user_sessions"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {x["name"] for x in inspect(bind).get_columns("export_batches")}
    if "idempotency_key" not in columns:
        op.add_column("export_batches", sa.Column("idempotency_key", sa.String(length=100), nullable=True))
    if "archive_path" not in columns:
        op.add_column("export_batches", sa.Column("archive_path", sa.String(length=500), nullable=True))
    if "archive_sha256" not in columns:
        op.add_column("export_batches", sa.Column("archive_sha256", sa.String(length=64), nullable=True))
    indexes = {x["name"] for x in inspect(bind).get_indexes("export_batches")}
    if "ix_export_batches_idempotency_key" not in indexes:
        op.create_index("ix_export_batches_idempotency_key", "export_batches", ["idempotency_key"], unique=True)


def downgrade():
    bind = op.get_bind()
    indexes = {x["name"] for x in inspect(bind).get_indexes("export_batches")}
    if "ix_export_batches_idempotency_key" in indexes:
        op.drop_index("ix_export_batches_idempotency_key", table_name="export_batches")
    columns = {x["name"] for x in inspect(bind).get_columns("export_batches")}
    for name in ("archive_sha256", "archive_path", "idempotency_key"):
        if name in columns:
            op.drop_column("export_batches", name)
