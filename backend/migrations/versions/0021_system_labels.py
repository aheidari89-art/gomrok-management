"""0.6.24: editable per-system titles (labels) with default rows."""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0021_system_labels"
down_revision = "0020_multi_system"
branch_labels = None
depends_on = None

DEFAULT_LABELS = {
    "truck": "تریلی",
    "case": "پرونده",
    "driver": "راننده",
    "owner": "صاحب بار",
    "cargo": "محموله",
    "expense": "هزینه",
    "receipt": "واریزی",
    "bank_account": "حساب بانکی",
    "declaration": "اظهارنامه",
}


def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "system_labels" not in tables:
        op.create_table(
            "system_labels",
            sa.Column("key", sa.String(60), primary_key=True),
            sa.Column("value", sa.String(240), nullable=False),
            sa.Column("updated_by", sa.String(36), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
    table = sa.table(
        "system_labels",
        sa.column("key", sa.String(60)),
        sa.column("value", sa.String(240)),
        sa.column("updated_by", sa.String(36)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    existing = {row[0] for row in bind.execute(sa.text("SELECT key FROM system_labels"))}
    now = datetime.now(timezone.utc)
    rows = [{"key": key, "value": value, "updated_by": None, "updated_at": now}
            for key, value in DEFAULT_LABELS.items() if key not in existing]
    if rows:
        op.bulk_insert(table, rows)


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "system_labels" in tables:
        op.drop_table("system_labels")
