"""Solar Hijri (Jalali) helpers for reports and file names; no external dependency."""
from datetime import datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import settings


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> tuple[int, int, int]:
    """Inverse of gregorian_to_jalali; used to build Jalali month/year report ranges."""
    jy += 1595
    days = -355668 + 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4 + jd
    days += (jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    leap = gy % 4 == 0 and (gy % 100 != 0 or gy % 400 == 0)
    month_days = [0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > month_days[gm]:
        gd -= month_days[gm]
        gm += 1
    return gy, gm, gd


def gregorian_to_jalali(gy: int, gm: int, gd: int) -> tuple[int, int, int]:
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + g_d_m[gm - 1]
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm, jd = 1 + days // 31, 1 + days % 31
    else:
        jm, jd = 7 + (days - 186) // 30, 1 + (days - 186) % 30
    return jy, jm, jd


@lru_cache(maxsize=4)
def app_tz(name: str | None = None) -> tzinfo:
    """App time zone. Windows has no system tz database; if the bundled tzdata is missing,
    fall back to Iran's fixed offset (UTC+03:30, no daylight saving since 2022) instead of crashing."""
    try:
        return ZoneInfo(name or settings.app_time_zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return timezone(timedelta(hours=3, minutes=30), "IRST")


def local(dt: datetime | None = None) -> datetime:
    dt = dt or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(app_tz())


def _jalali_text(d: datetime) -> str:
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def jalali_date(dt: datetime | None) -> str | None:
    """'1405/09/08' in the app time zone."""
    return None if dt is None else _jalali_text(local(dt))


def local_time(dt: datetime | None) -> str | None:
    """'06:56' in the app time zone."""
    return None if dt is None else local(dt).strftime("%H:%M")


def stored_local(dt: datetime | None) -> datetime | None:
    """Business timestamps in SQLite are naive local wall time; aware values convert to the app time zone."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=app_tz())
    return dt.astimezone(app_tz())


def stored_naive(dt: datetime | None) -> datetime | None:
    """Naive local wall time for comparisons with SQLite business timestamp columns."""
    value = stored_local(dt)
    return value.replace(tzinfo=None) if value is not None else None


def sql_bound(db, dt: datetime | None) -> datetime | None:
    """SQL comparison bound for business timestamps; SQLite stores them as naive local wall time."""
    if dt is None:
        return None
    if db.get_bind().dialect.name == "sqlite":
        return stored_naive(dt)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=app_tz())


def stored_jalali_date(dt: datetime | None) -> str | None:
    """Jalali date of a stored business timestamp without shifting SQLite wall time."""
    return None if dt is None else _jalali_text(stored_local(dt))


def stored_local_time(dt: datetime | None) -> str | None:
    """HH:MM of a stored business timestamp without shifting SQLite wall time."""
    return None if dt is None else stored_local(dt).strftime("%H:%M")


def file_stamp(dt: datetime | None = None) -> str:
    """Sortable Jalali stamp used in every generated file name: 14050908-065600."""
    d = local(dt)
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return f"{jy:04d}{jm:02d}{jd:02d}-{d.strftime('%H%M%S')}"
