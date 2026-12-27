"""Case breakdown report: group visible cases by cargo type, owner, driver or plate."""
from __future__ import annotations

from app.services.normalization import normalize_search_text

# key -> (dimension label, label used when the case has no value in this dimension)
BREAKDOWN_DIMENSIONS: dict[str, tuple[str, str]] = {
    "cargo_type": ("نوع محموله", "بدون نوع محموله"),
    "cargo_owner": ("صاحب بار", "بدون صاحب بار"),
    "driver_name": ("راننده", "بدون راننده"),
    "tractor_plate": ("تریلی (پلاک)", "بدون پلاک"),
}
BREAKDOWN_DIMENSION_PATTERN = "^(" + "|".join(BREAKDOWN_DIMENSIONS) + ")$"


def _assemble_breakdown(buckets: dict[str, dict[str, int]], dimension: str, query: str | None,
                        range_label: str) -> dict:
    dimension_label, _missing_label = BREAKDOWN_DIMENSIONS[dimension]
    groups = [{
        "label": label,
        "case_count": bucket["case_count"],
        "expenses_rial": bucket["expenses_rial"],
        "receipts_rial": bucket["receipts_rial"],
        "balance_rial": bucket["receipts_rial"] - bucket["expenses_rial"],
        "avg_expense_rial": round(bucket["expenses_rial"] / bucket["case_count"]) if bucket["case_count"] else 0,
    } for label, bucket in buckets.items()]
    groups.sort(key=lambda item: (-item["expenses_rial"], -item["case_count"], item["label"]))
    expenses = sum(item["expenses_rial"] for item in groups)
    receipts = sum(item["receipts_rial"] for item in groups)
    count = sum(item["case_count"] for item in groups)
    return {
        "dimension": dimension,
        "dimension_label": dimension_label,
        "dimensions": [{"key": key, "label": label} for key, (label, _missing) in BREAKDOWN_DIMENSIONS.items()],
        "filters": {"q": (query or "").strip()},
        "range_label": range_label,
        "groups": groups,
        "totals": {
            "group_count": len(groups),
            "case_count": count,
            "expenses_rial": expenses,
            "receipts_rial": receipts,
            "balance_rial": receipts - expenses,
            "avg_expense_rial": round(expenses / count) if count else 0,
        },
    }


def build_case_breakdown_from_groups(group_rows: list[dict], dimension: str, query: str | None = None,
                                     range_label: str = "همه تاریخ‌ها") -> dict:
    """Assemble the report from rows already grouped and summed in the database.

    Each input row needs: label, case_count, expenses_rial, receipts_rial.
    Label search still uses normalized Persian text, so it runs on the small group list.
    """
    if dimension not in BREAKDOWN_DIMENSIONS:
        raise ValueError(f"unknown breakdown dimension: {dimension}")
    _dimension_label, missing_label = BREAKDOWN_DIMENSIONS[dimension]
    needle = normalize_search_text(str(query or ""))
    buckets: dict[str, dict[str, int]] = {}
    for row in group_rows:
        raw = row.get("label")
        label = (str(raw).strip() if raw is not None else "") or missing_label
        if needle and needle not in normalize_search_text(label):
            continue
        bucket = buckets.setdefault(label, {"case_count": 0, "expenses_rial": 0, "receipts_rial": 0})
        bucket["case_count"] += int(row.get("case_count") or 0)
        bucket["expenses_rial"] += int(row.get("expenses_rial") or 0)
        bucket["receipts_rial"] += int(row.get("receipts_rial") or 0)
    return _assemble_breakdown(buckets, dimension, query, range_label)


def build_case_breakdown(cases: list[dict], dimension: str, query: str | None = None,
                         range_label: str = "همه تاریخ‌ها") -> dict:
    """Compatibility helper: group case rows already in memory by one dimension and apply a label search."""
    if dimension not in BREAKDOWN_DIMENSIONS:
        raise ValueError(f"unknown breakdown dimension: {dimension}")
    _dimension_label, missing_label = BREAKDOWN_DIMENSIONS[dimension]
    needle = normalize_search_text(str(query or ""))
    buckets: dict[str, dict[str, int]] = {}
    for row in cases:
        raw = row.get(dimension)
        label = (str(raw).strip() if raw is not None else "") or missing_label
        if needle and needle not in normalize_search_text(label):
            continue
        bucket = buckets.setdefault(label, {"case_count": 0, "expenses_rial": 0, "receipts_rial": 0})
        bucket["case_count"] += 1
        bucket["expenses_rial"] += int(row.get("expenses_rial") or 0)
        bucket["receipts_rial"] += int(row.get("receipts_rial") or 0)
    return _assemble_breakdown(buckets, dimension, query, range_label)
