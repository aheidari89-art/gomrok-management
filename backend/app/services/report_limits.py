"""Limits shared by report endpoints and exports (date span and row count)."""
from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException

from app.core.config import settings
from app.services.jalali import stored_naive


def report_max_rows() -> int:
    return max(0, int(settings.report_max_rows))


def validate_report_range(from_date: datetime | None, to_date: datetime | None) -> None:
    """Reject a reversed date range and a range wider than the configured day cap."""
    if from_date is None or to_date is None:
        return
    start = stored_naive(from_date)
    end = stored_naive(to_date)
    if start is None or end is None:
        return
    if end < start:
        raise HTTPException(422, "تاریخ پایان گزارش نباید قبل از تاریخ شروع باشد")
    max_days = int(settings.report_max_range_days)
    if max_days > 0 and (end - start).total_seconds() > max_days * 86400:
        raise HTTPException(422, f"بازه تاریخ گزارش حداکثر {max_days} روز است؛ لطفاً بازه را کوتاه‌تر انتخاب کنید")


def enforce_report_limit(count: int, item_label: str = "رکورد") -> None:
    """Reject a report when its row count is above the configured cap."""
    max_rows = report_max_rows()
    if max_rows and count > max_rows:
        raise HTTPException(
            422,
            f"تعداد {item_label} گزارش ({count:,}) از سقف مجاز ({max_rows:,}) بیشتر است؛ "
            "بازه تاریخ یا فیلترها را محدودتر کنید",
        )
