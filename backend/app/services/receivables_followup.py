"""Collection follow-ups for debts: shared status labels and report row fields.

A follow-up belongs to one case or one cargo owner. Both use the same table
and the same report fields, so the aging and profit reports share this module.
"""
from __future__ import annotations

from collections.abc import Callable

FOLLOWUP_STATUSES: tuple[tuple[str, str], ...] = (
    ("NEW", "در انتظار پیگیری"),
    ("CALLED", "پیگیری‌شده"),
    ("PROMISED", "قول پرداخت"),
    ("PAID", "تسویه‌شده"),
)
FOLLOWUP_LABELS: dict[str, str] = dict(FOLLOWUP_STATUSES)
DEFAULT_FOLLOWUP_STATUS = "NEW"
TARGET_CASE = "CASE"
TARGET_OWNER = "OWNER"
NO_OWNER_KEY = "none"
FOLLOWUP_STATUS_PATTERN = "^(" + "|".join(key for key, _label in FOLLOWUP_STATUSES) + ")$"


def status_options() -> list[dict]:
    """Status choices shown in the report forms."""
    return [{"key": key, "label": label} for key, label in FOLLOWUP_STATUSES]


def followup_fields(status: str | None, promise_date_jalali: str | None = None,
                    reminder: str | None = None) -> dict:
    """Report fields of one follow-up; a missing or unknown status becomes NEW."""
    if status not in FOLLOWUP_LABELS:
        status = DEFAULT_FOLLOWUP_STATUS
    return {"followup_status": status, "followup_label": FOLLOWUP_LABELS[status],
            "promise_date_jalali": promise_date_jalali, "reminder": reminder}


def attach_followups(rows: list[dict], followups: dict[str, dict] | None = None,
                     key: Callable[[dict], str] | None = None,
                     status: str | None = None) -> list[dict]:
    """Attach saved follow-ups; when status is given keep only rows with that status."""
    saved_by_key = followups or {}
    get_key = key or (lambda row: row["case_id"])
    for row in rows:
        row.update(saved_by_key.get(get_key(row)) or followup_fields(None))
    if status:
        return [row for row in rows if row["followup_status"] == status]
    return rows
