#!/usr/bin/env python3
"""Read-only EXPLAIN helper for GOMROK's hot PostgreSQL/SQLite queries.

On PostgreSQL this runs EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) for representative
case, report, bank and incremental-sync queries. On SQLite it runs EXPLAIN QUERY PLAN
and measures each query's execution time. It only runs SELECT statements.

Examples:
    python scripts/explain_queries.py --database-url postgresql://gomrok:pass@host:5432/gomrok
    python scripts/explain_queries.py --database-url sqlite:///./var/gomrok.sqlite3

Run it against a staging copy, or production during low load. EXPLAIN ANALYZE executes
each SELECT, so a report query can be heavy on a very large database.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.types import DateTime

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models import utcnow  # noqa: E402


def normalize_database_url(value: str) -> str:
    url = value.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _scalar(connection, sql: str, params: dict | None = None):
    return connection.execute(text(sql), params or {}).scalar()


def _collection(connection) -> dict:
    case_id = _scalar(connection, "SELECT id FROM truck_cases ORDER BY entry_at DESC LIMIT 1")
    user_id = _scalar(connection, "SELECT created_by FROM truck_cases "
                                  "WHERE created_by IS NOT NULL ORDER BY entry_at DESC LIMIT 1")
    account = _scalar(connection, "SELECT bank_account FROM bank_lines "
                                  "WHERE bank_account IS NOT NULL AND is_deleted = false "
                                  "ORDER BY occurred_at DESC LIMIT 1")
    candidates = [_scalar(connection, sql) for sql in (
        "SELECT MAX(updated_at) FROM truck_cases",
        "SELECT MAX(updated_at) FROM expenses",
        "SELECT MAX(updated_at) FROM receipts",
        "SELECT MAX(uploaded_at) FROM attachments",
    )]
    candidates = [value if isinstance(value, datetime) else
                  datetime.fromisoformat(value) for value in candidates if value is not None]
    since = max(candidates) - timedelta(days=7) if candidates else None
    period_end = _scalar(connection, "SELECT MAX(occurred_at) FROM bank_lines")
    if isinstance(period_end, str):
        period_end = datetime.fromisoformat(period_end)
    if period_end is None:
        period_end = utcnow()
    period_start = period_end - timedelta(days=30)
    return {"case_id": case_id, "user_id": user_id, "bank_account": account,
            "since": since, "period_start": period_start, "period_end": period_end}


QUERIES = (
    ("active_expenses_by_case", """
        SELECT id, occurred_at, amount_rial
        FROM expenses
        WHERE truck_case_id = :case_id AND is_deleted = false
        ORDER BY occurred_at
    """, ("case_id",)),
    ("active_receipts_by_case", """
        SELECT id, occurred_at, amount_rial
        FROM receipts
        WHERE truck_case_id = :case_id AND is_deleted = false
        ORDER BY occurred_at
    """, ("case_id",)),
    ("case_receipt_total", """
        SELECT truck_case_id, SUM(amount_rial)
        FROM receipts
        WHERE truck_case_id = :case_id AND is_deleted = false
        GROUP BY truck_case_id
    """, ("case_id",)),
    ("bank_lines_period", """
        SELECT id, occurred_at, credit_rial, debit_rial
        FROM bank_lines
        WHERE is_deleted = false AND bank_account = :bank_account
          AND occurred_at >= :period_start AND occurred_at <= :period_end
        ORDER BY occurred_at, created_at, id
    """, ("bank_account", "period_start", "period_end")),
    ("bank_account_summary", """
        SELECT bank_account, SUM(credit_rial - debit_rial)
        FROM bank_lines
        WHERE is_deleted = false AND bank_account = :bank_account
        GROUP BY bank_account
    """, ("bank_account",)),
    ("recorder_cases", """
        SELECT id, case_number
        FROM truck_cases
        WHERE created_by = :user_id
        ORDER BY entry_at DESC
        LIMIT 100
    """, ("user_id",)),
    ("recent_active_expenses", """
        SELECT id, occurred_at, amount_rial
        FROM expenses
        WHERE is_deleted = false AND occurred_at >= :period_start
        ORDER BY occurred_at DESC
        LIMIT 500
    """, ("period_start",)),
    ("changed_cases_since", """
        SELECT id FROM truck_cases WHERE updated_at >= :since
    """, ("since",)),
    ("changed_expenses_since", """
        SELECT id FROM expenses WHERE updated_at >= :since
    """, ("since",)),
    ("changed_receipts_since", """
        SELECT id FROM receipts WHERE updated_at >= :since
    """, ("since",)),
    ("changed_attachments_since", """
        SELECT id FROM attachments WHERE uploaded_at >= :since
    """, ("since",)),
    ("deleted_expenses_since", """
        SELECT id FROM expenses WHERE is_deleted = true AND updated_at >= :since ORDER BY id
    """, ("since",)),
    ("recorder_status_counts", """
        SELECT status, COUNT(id) FROM truck_cases
        WHERE created_by = :user_id GROUP BY status
    """, ("user_id",)),
)


def explain(database_url: str) -> int:
    url = normalize_database_url(database_url)
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            params = _collection(connection)
            is_postgres = engine.dialect.name == "postgresql"
            print(f"database: {url.split('@')[-1] if '@' in url else url}")
            print(f"dialect: {engine.dialect.name}")
            for name, sql, required in QUERIES:
                values = {key: params[key] for key in required if params.get(key) is not None}
                if len(values) != len(required):
                    print(f"\n== {name}: skipped (no matching sample rows) ==")
                    continue
                print(f"\n== {name} ==")
                if is_postgres:
                    statement = text("EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " + sql).bindparams(
                        *[bindparam(key, type_=DateTime) for key in ("since", "period_start", "period_end") if key in values])
                    for line in connection.execute(statement, values).scalars():
                        print(line)
                else:
                    statement = text("EXPLAIN QUERY PLAN " + sql).bindparams(
                        *[bindparam(key, type_=DateTime) for key in ("since", "period_start", "period_end") if key in values])
                    for row in connection.execute(statement, values):
                        print(row[-1])
                    timed = text(sql).bindparams(
                        *[bindparam(key, type_=DateTime) for key in ("since", "period_start", "period_end") if key in values])
                    started = time.perf_counter()
                    connection.execute(timed, values).fetchall()
                    print(f"execution_time_ms: {(time.perf_counter() - started) * 1000:.2f}")
    finally:
        engine.dispose()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""),
                        help="PostgreSQL or SQLite database URL (default: DATABASE_URL)")
    args = parser.parse_args()
    if not args.database_url:
        parser.error("--database-url or DATABASE_URL is required")
    return explain(args.database_url)


if __name__ == "__main__":
    raise SystemExit(main())
