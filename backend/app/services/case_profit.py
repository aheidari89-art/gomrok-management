"""Per-case profit and loss report: fixed/variable expenses, receipts, balance and margin.

The report is read-only. Rows carry case_id and owner_id, and follow-up fields
come from the same saved records and labels as the aging report.
"""
from __future__ import annotations

from app.services.receivables_aging import available_owners, filter_by_owner
from app.services.receivables_followup import attach_followups, status_options

PROFIT_STATUSES: tuple[tuple[str, str], ...] = (
    ("PROFIT", "سودده"),
    ("LOSS", "زیان‌ده"),
    ("SETTLED", "تسویه"),
)
PROFIT_LABELS: dict[str, str] = dict(PROFIT_STATUSES)


def case_status(balance: int) -> str:
    if balance > 0:
        return "PROFIT"
    if balance < 0:
        return "LOSS"
    return "SETTLED"


def profit_margin(balance: int, receipts: int) -> float | None:
    """Profit margin percent = balance / receipts * 100; no receipts means no margin."""
    if not receipts:
        return None
    return round(balance / receipts * 100, 1)


def profit_rows(case_rows: list[dict]) -> list[dict]:
    """Build one report row per case.

    Each input row needs: case_id, case_number, tractor_plate, owner_id,
    owner_name, entry_date_jalali, fixed_rial, variable_rial, receipts_rial.
    """
    rows: list[dict] = []
    for item in case_rows:
        fixed = int(item.get("fixed_rial") or 0)
        variable = int(item.get("variable_rial") or 0)
        expenses = fixed + variable
        receipts = int(item.get("receipts_rial") or 0)
        balance = receipts - expenses
        status = case_status(balance)
        rows.append({
            "case_id": item.get("case_id"),
            "case_number": item.get("case_number"),
            "tractor_plate": item.get("tractor_plate"),
            "owner_id": item.get("owner_id"),
            "owner_name": item.get("owner_name") or "بدون صاحب بار",
            "entry_date_jalali": item.get("entry_date_jalali"),
            "fixed_rial": fixed,
            "variable_rial": variable,
            "expenses_rial": expenses,
            "receipts_rial": receipts,
            "balance_rial": balance,
            "margin_percent": profit_margin(balance, receipts),
            "status": status,
            "status_label": PROFIT_LABELS[status],
        })
    rows.sort(key=lambda row: (row["entry_date_jalali"] or "", row["case_number"] or ""))
    return rows


def build_case_profit(case_rows: list[dict], range_label: str, owner_id: str | None = None,
                      followups: dict[str, dict] | None = None) -> dict:
    all_rows = profit_rows(case_rows)
    rows = attach_followups(filter_by_owner(all_rows, owner_id), followups)
    owner_choices = available_owners(all_rows)
    owner_names = {item["id"]: item["name"] for item in owner_choices}

    def total(key: str) -> int:
        return sum(row[key] for row in rows)

    receipts = total("receipts_rial")
    balance = total("balance_rial")
    return {
        "range_label": range_label,
        "followup_statuses": status_options(),
        "available_owners": owner_choices,
        "filters": {"owner_id": owner_id, "owner_name": owner_names.get(owner_id) if owner_id else None},
        "cases": rows,
        "totals": {
            "case_count": len(rows),
            "profit_case_count": sum(1 for row in rows if row["status"] == "PROFIT"),
            "loss_case_count": sum(1 for row in rows if row["status"] == "LOSS"),
            "settled_case_count": sum(1 for row in rows if row["status"] == "SETTLED"),
            "fixed_rial": total("fixed_rial"),
            "variable_rial": total("variable_rial"),
            "expenses_rial": total("expenses_rial"),
            "receipts_rial": receipts,
            "balance_rial": balance,
            "margin_percent": profit_margin(balance, receipts),
        },
    }
