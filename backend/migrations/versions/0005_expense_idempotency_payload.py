"""Bind client expense idempotency keys to the complete original request."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0005_expense_idempotency_payload"
down_revision = "0004_security_audit_guards"
branch_labels = None
depends_on = None


def upgrade():
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("expenses")}
    if "client_payload_hash" not in columns:
        op.add_column("expenses", sa.Column("client_payload_hash", sa.String(length=64), nullable=True))


def downgrade():
    columns = {item["name"] for item in inspect(op.get_bind()).get_columns("expenses")}
    if "client_payload_hash" in columns:
        op.drop_column("expenses", "client_payload_hash")
