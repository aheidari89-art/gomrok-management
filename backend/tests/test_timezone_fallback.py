from datetime import datetime, timezone
from unittest import mock

from app.services import jalali


def test_missing_tz_database_falls_back_to_iran_offset():
    jalali.app_tz.cache_clear()
    with mock.patch.object(jalali, "ZoneInfo", side_effect=jalali.ZoneInfoNotFoundError("x")):
        stamp = jalali.file_stamp(datetime(2026, 11, 29, 3, 0, tzinfo=timezone.utc))
    jalali.app_tz.cache_clear()
    assert stamp == "14050908-063000"
