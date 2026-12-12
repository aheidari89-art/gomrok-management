from datetime import date, datetime
from app.services.jalali import app_tz
from app.core.config import settings
from sqlalchemy import select, func
from app.models import TruckCase


def jalali_year(gdate: date) -> int:
    # Gregorian -> Jalali year (year is sufficient for the serial number).
    gy = gdate.year
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gdate.month > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + g_d_m[gdate.month - 1] + gdate.day
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
    return jy


def next_case_number(db, today: date | None = None) -> str:
    year = jalali_year(today or datetime.now(app_tz()).date())
    prefix = f"TR-{year}-"
    count = db.scalar(select(func.count()).select_from(TruckCase).where(TruckCase.case_number.like(prefix + "%"))) or 0
    # Count-based sequencing is protected by the unique constraint; callers retry on collision.
    return f"{prefix}{count + 1:06d}"
