"""Receivables aging report: open case debts grouped into age buckets per cargo owner.

The report is read-only. Case rows carry case_id and owner rows carry owner_id,
so filters and follow-up fields attach by id without changing the response shape.
"""
from __future__ import annotations

from datetime import date

from app.services.receivables_followup import (FOLLOWUP_LABELS, NO_OWNER_KEY, attach_followups,
                                               status_options)

DUE_DAYS = 60

# (key, label, last day); None = no upper limit. The first bucket starts at day 0.
BUCKETS: tuple[tuple[str, str, int | None], ...] = (
    ("d0_30", "۰ تا ۳۰ روز", 30),
    ("d31_60", "۳۱ تا ۶۰ روز", 60),
    ("d61_90", "۶۱ تا ۹۰ روز", 90),
    ("d91_plus", "بیش از ۹۰ روز", None),
)
BUCKET_COLUMNS: tuple[str, ...] = tuple(key for key, _label, _end in BUCKETS)
BUCKET_LABELS: dict[str, str] = {key: label for key, label, _end in BUCKETS}

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _search_text(value: str | None) -> str:
    """Normalize digits, Arabic/Persian letters and separators for plate and case number search."""
    text = (value or "").translate(_DIGITS).replace("ي", "ی").replace("ك", "ک").casefold()
    return "".join(ch for ch in text if not ch.isspace() and ch not in "-–—_")


def filter_by_owner(rows: list[dict], owner_id: str | None) -> list[dict]:
    """Keep rows of one owner; 'none' means rows without a cargo owner."""
    if owner_id == NO_OWNER_KEY:
        return [row for row in rows if not row.get("owner_id")]
    if owner_id:
        return [row for row in rows if row.get("owner_id") == owner_id]
    return rows


def available_owners(rows: list[dict]) -> list[dict]:
    """Owners that have at least one row (the owner filter choices)."""
    seen: dict[str, dict] = {}
    for row in rows:
        key = row.get("owner_id") or NO_OWNER_KEY
        seen.setdefault(key, {"id": key, "name": row["owner_name"]})
    return sorted(seen.values(), key=lambda item: item["name"])


def filter_aging_rows(rows: list[dict], owner_id: str | None = None, bucket: str | None = None,
                      query: str | None = None) -> list[dict]:
    """Keep rows that match the owner, age bucket and case number/plate search."""
    rows = filter_by_owner(rows, owner_id)
    if bucket:
        rows = [row for row in rows if row["bucket"] == bucket]
    if query and query.strip():
        needle = _search_text(query)
        rows = [row for row in rows if needle in _search_text(row.get("case_number"))
                or needle in _search_text(row.get("tractor_plate"))]
    return rows


def bucket_of(days: int) -> str:
    for key, _label, end in BUCKETS:
        if end is None or days <= end:
            return key
    return BUCKETS[-1][0]


def aging_rows(case_rows: list[dict], as_of: date, due_days: int = DUE_DAYS) -> list[dict]:
    """Open cases (debt > 0) with age in days, bucket key and overdue flag.

    Each input row needs: case_id, case_number, tractor_plate, owner_id,
    owner_name, entry_date, entry_date_jalali, expenses_rial, receipts_rial.
    """
    rows: list[dict] = []
    for item in case_rows:
        expenses = int(item.get("expenses_rial") or 0)
        receipts = int(item.get("receipts_rial") or 0)
        debt = expenses - receipts
        entry_date = item["entry_date"]
        if debt <= 0 or entry_date > as_of:
            continue
        days = (as_of - entry_date).days
        rows.append({
            "case_id": item.get("case_id"),
            "case_number": item.get("case_number"),
            "tractor_plate": item.get("tractor_plate"),
            "owner_id": item.get("owner_id"),
            "owner_name": item.get("owner_name") or "بدون صاحب بار",
            "entry_date_jalali": item.get("entry_date_jalali"),
            "age_days": days,
            "bucket": bucket_of(days),
            "expenses_rial": expenses,
            "receipts_rial": receipts,
            "debt_rial": debt,
            "overdue": days > due_days,
        })
    rows.sort(key=lambda row: (-row["age_days"], -row["debt_rial"], row["case_number"] or ""))
    return rows


def owner_summaries(rows: list[dict]) -> list[dict]:
    """Debt summary per cargo owner with one amount per age bucket."""
    owners: dict[str, dict] = {}
    for row in rows:
        key = row.get("owner_id") or NO_OWNER_KEY
        summary = owners.setdefault(key, {
            "owner_id": row.get("owner_id"),
            "owner_name": row["owner_name"],
            "case_count": 0,
            "debt_rial": 0,
            "overdue_rial": 0,
            "oldest_days": 0,
            "buckets": {bucket: 0 for bucket in BUCKET_COLUMNS},
        })
        summary["case_count"] += 1
        summary["debt_rial"] += row["debt_rial"]
        summary["buckets"][row["bucket"]] += row["debt_rial"]
        if row["overdue"]:
            summary["overdue_rial"] += row["debt_rial"]
        summary["oldest_days"] = max(summary["oldest_days"], row["age_days"])
    return sorted(owners.values(), key=lambda item: (-item["debt_rial"], item["owner_name"]))


def _case_totals(rows: list[dict]) -> dict:
    buckets = {key: 0 for key in BUCKET_COLUMNS}
    for row in rows:
        buckets[row["bucket"]] += row["debt_rial"]
    return {"case_count": len(rows), "debt_rial": sum(row["debt_rial"] for row in rows),
            "overdue_rial": sum(row["debt_rial"] for row in rows if row["overdue"]), "buckets": buckets}


def _owner_totals(owners: list[dict]) -> dict:
    return {"case_count": sum(owner["case_count"] for owner in owners),
            "debt_rial": sum(owner["debt_rial"] for owner in owners),
            "overdue_rial": sum(owner["overdue_rial"] for owner in owners),
            "buckets": {key: sum(owner["buckets"][key] for owner in owners) for key in BUCKET_COLUMNS}}


def build_receivables_aging(case_rows: list[dict], as_of: date, as_of_jalali: str,
                            due_days: int = DUE_DAYS, owner_id: str | None = None,
                            bucket: str | None = None, query: str | None = None,
                            followup_status: str | None = None,
                            followups: dict[str, dict] | None = None,
                            owner_followups: dict[str, dict] | None = None) -> dict:
    all_rows = aging_rows(case_rows, as_of, due_days)
    filtered_rows = filter_aging_rows(all_rows, owner_id, bucket, query)
    # Cases filter by case follow-up; owners filter by owner follow-up and still summarize all
    # cases that match the other filters. Each table has its own totals.
    rows = attach_followups(filtered_rows, followups, status=followup_status)
    owners = attach_followups(owner_summaries(filtered_rows), owner_followups,
                              lambda owner: owner.get("owner_id") or NO_OWNER_KEY, status=followup_status)
    owner_choices = available_owners(all_rows)
    owner_names = {item["id"]: item["name"] for item in owner_choices}
    return {
        "as_of_date": as_of.isoformat(),
        "as_of_jalali": as_of_jalali,
        "due_days": due_days,
        "buckets": [{"key": key, "label": BUCKET_LABELS[key]} for key in BUCKET_COLUMNS],
        "followup_statuses": status_options(),
        "available_owners": owner_choices,
        "filters": {"owner_id": owner_id, "owner_name": owner_names.get(owner_id) if owner_id else None,
                    "bucket": bucket, "bucket_label": BUCKET_LABELS.get(bucket) if bucket else None,
                    "query": query.strip() if query and query.strip() else None,
                    "followup_status": followup_status,
                    "followup_label": FOLLOWUP_LABELS.get(followup_status) if followup_status else None},
        "owners": owners,
        "cases": rows,
        "totals": _case_totals(rows),
        "owner_totals": _owner_totals(owners),
    }
