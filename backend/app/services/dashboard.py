"""Dashboard numbers: period cards, comparison with the previous month/year and a 12-month trend.

All inputs are already scoped to the cases the user may see. The service only
computes Jalali periods and sums; it does not touch the database.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from app.services.jalali import gregorian_to_jalali, jalali_to_gregorian, stored_jalali_date, stored_local

MONTH_NAMES = ("فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
               "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند")
TREND_MONTHS = 12
CARD_SPECS: tuple[tuple[str, str, str], ...] = (
    ("case_count", "پرونده‌های دوره", "count"),
    ("expenses_rial", "هزینه‌های دوره", "money"),
    ("receipts_rial", "واریزی‌های دوره", "money"),
    ("balance_rial", "خالص واریزی منهای هزینه", "money"),
    ("open_debt_rial", "مطالبات باز", "money"),
)


def _month_label(key: str) -> str:
    """'1405/09' -> 'آذر 1405'."""
    year, month = key.split("/")
    return f"{MONTH_NAMES[int(month) - 1]} {year}"


def _jalali_text(value: date) -> str:
    jy, jm, jd = gregorian_to_jalali(value.year, value.month, value.day)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def _month_start(jy: int, jm: int) -> date:
    return date(*jalali_to_gregorian(jy, jm, 1))


def _shift_month(jy: int, jm: int, delta: int) -> tuple[int, int]:
    index = jy * 12 + (jm - 1) + delta
    return index // 12, index % 12 + 1


def _period(period: str, jy: int, jm: int) -> dict:
    """Start (inclusive) and next start (exclusive) of the Jalali month or year."""
    if period == "year":
        start, end = _month_start(jy, 1), _month_start(jy + 1, 1)
        label, from_jalali = f"سال {jy}", f"{jy:04d}/01/01"
    else:
        next_jy, next_jm = _shift_month(jy, jm, 1)
        start, end = _month_start(jy, jm), _month_start(next_jy, next_jm)
        label, from_jalali = f"{MONTH_NAMES[jm - 1]} {jy}", f"{jy:04d}/{jm:02d}/01"
    return {"label": label, "start": start, "end": end, "from_jalali": from_jalali,
            "to_jalali": _jalali_text(end - timedelta(days=1))}


def _previous_period(period: str, jy: int, jm: int) -> dict:
    if period == "year":
        return _period("year", jy - 1, jm)
    return _period("month", *_shift_month(jy, jm, -1))


def _in_period(moment: datetime, start: date, end: date) -> bool:
    return start <= stored_local(moment).date() < end


def dashboard_window(period: str, anchor_jalali: tuple[int, int, int]) -> tuple[date, date]:
    """Dates the dashboard needs: earliest start of trend/previous period and end of current period."""
    jy, jm, _jd = anchor_jalali
    previous = _previous_period(period, jy, jm)
    trend_start = _month_start(*_shift_month(jy, jm, -(TREND_MONTHS - 1)))
    return min(trend_start, previous["start"]), _period(period, jy, jm)["end"]


def delta_percent(current: int, previous: int | None) -> float | None:
    if not previous:
        return None
    return round((current - previous) / abs(previous) * 100, 1)


def _sum_period(events: list[dict], start: date, end: date) -> int:
    return sum(event["amount_rial"] for event in events if _in_period(event["at"], start, end))


def _month_key(moment: datetime) -> str:
    return (stored_jalali_date(moment) or "")[:7]


def dashboard_periods(period: str, anchor_jalali: tuple[int, int, int]) -> tuple[dict, dict, list[dict]]:
    """Current period, previous period and the 12 trend months with Gregorian bounds."""
    jy, jm, _jd = anchor_jalali
    current = _period(period, jy, jm)
    previous = _previous_period(period, jy, jm)
    trend_start = _shift_month(jy, jm, -(TREND_MONTHS - 1))
    trend = []
    for index in range(TREND_MONTHS):
        year, month = _shift_month(*trend_start, index)
        bounds = _period("month", year, month)
        trend.append({"key": f"{year:04d}/{month:02d}", "start": bounds["start"], "end": bounds["end"]})
    return current, previous, trend


def build_dashboard_from_aggregates(period: str, anchor_jalali: tuple[int, int, int],
                                    current_totals: dict, previous_totals: dict,
                                    trend_totals: dict[str, dict], open_debt_rial: int) -> dict:
    """Build the dashboard from totals already grouped in SQL by the caller."""
    jy, jm, jd = anchor_jalali
    current, previous, trend_months = dashboard_periods(period, anchor_jalali)

    def totals(values: dict) -> dict:
        return {key: int(values.get(key, 0) or 0) for key in ("case_count", "expenses_rial", "receipts_rial")}

    current_values = totals(current_totals)
    previous_values = totals(previous_totals)

    def card(value: int, previous_value: int | None = None) -> dict:
        return {"value": value, "previous": previous_value,
                "delta_percent": delta_percent(value, previous_value)}

    cards = {key: card(current_values[key], previous_values[key])
             for key in ("case_count", "expenses_rial", "receipts_rial")}
    cards["balance_rial"] = card(cards["receipts_rial"]["value"] - cards["expenses_rial"]["value"],
                                 cards["receipts_rial"]["previous"] - cards["expenses_rial"]["previous"])
    cards["open_debt_rial"] = card(int(open_debt_rial or 0))

    trend = []
    for month in trend_months:
        key = month["key"]
        values = totals(trend_totals.get(key, {}))
        trend.append({"key": key, "label": _month_label(key), **values})

    return {
        "period": period,
        "anchor_jalali": f"{jy:04d}/{jm:02d}/{jd:02d}",
        "current": {key: current[key] for key in ("label", "from_jalali", "to_jalali")},
        "previous": {key: previous[key] for key in ("label", "from_jalali", "to_jalali")},
        "cards": cards,
        "trend": trend,
    }


def build_dashboard(cases: list[dict], expenses: list[dict], receipts: list[dict], open_debt_rial: int,
                    period: str, anchor_jalali: tuple[int, int, int]) -> dict:
    """Compatibility helper for callers that already have event rows in memory."""
    current, previous, trend_months = dashboard_periods(period, anchor_jalali)

    def totals(start: date, end: date) -> dict:
        return {
            "case_count": sum(1 for item in cases if _in_period(item["at"], start, end)),
            "expenses_rial": _sum_period(expenses, start, end),
            "receipts_rial": _sum_period(receipts, start, end),
        }

    trend_totals = {month["key"]: {"case_count": 0, "expenses_rial": 0, "receipts_rial": 0}
                    for month in trend_months}

    def fill_trend(events: list[dict], field: str, count: bool = False) -> None:
        for item in events:
            row = trend_totals.get(_month_key(item["at"]))
            if row is not None:
                row[field] += 1 if count else item["amount_rial"]

    fill_trend(cases, "case_count", count=True)
    fill_trend(expenses, "expenses_rial")
    fill_trend(receipts, "receipts_rial")
    return build_dashboard_from_aggregates(
        period, anchor_jalali, totals(current["start"], current["end"]),
        totals(previous["start"], previous["end"]), trend_totals, int(open_debt_rial or 0))
