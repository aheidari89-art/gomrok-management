"""0.6.26: composite indexes for hot queries and incremental sync lookups."""
from alembic import op
import sqlalchemy as sa

from app.db.schema_guards import NEW_QUERY_INDEXES, ensure_query_indexes

revision = "0025_query_indexes"
down_revision = "0024_report_summaries"
branch_labels = None
depends_on = None

OLD_INDEXES = (
    ("ix_expenses_case_date", "expenses", ("truck_case_id", "occurred_at")),
    ("ix_receipts_case_date", "receipts", ("truck_case_id", "occurred_at")),
)


def _index_names(bind, table: str) -> set[str]:
    insp = sa.inspect(bind)
    if table not in set(insp.get_table_names()):
        return set()
    return {index["name"] for index in insp.get_indexes(table) if index.get("name")}


def upgrade():
    # Creates the new indexes if missing and removes the narrower case/date indexes.
    ensure_query_indexes(op.get_bind())


def downgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for name, table, _columns in NEW_QUERY_INDEXES:
        if table in tables and name in _index_names(bind, table):
            op.drop_index(name, table_name=table)
    for name, table, columns in OLD_INDEXES:
        if table in tables and name not in _index_names(bind, table):
            op.create_index(name, table, list(columns))
