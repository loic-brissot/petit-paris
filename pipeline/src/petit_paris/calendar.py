"""Day types (docs/formats.md §1.2): weekday, saturday, sunday_holiday (Sunday or French public
holiday), and the Europe/Paris clock."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from functools import cache
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
DAY_TYPES = ("weekday", "saturday", "sunday_holiday")


def easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


@cache
def holidays(year: int) -> frozenset[date]:
    """French (metropolitan) public holidays."""
    e = easter(year)
    fixed = [(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)]
    days = {date(year, m, d) for m, d in fixed}
    days |= {e + timedelta(days=1), e + timedelta(days=39), e + timedelta(days=50)}
    return frozenset(days)


def day_type(d: date) -> str:
    if d.weekday() == 6 or d in holidays(d.year):
        return "sunday_holiday"
    if d.weekday() == 5:
        return "saturday"
    return "weekday"


def day_type_index(d: date) -> int:
    return DAY_TYPES.index(day_type(d))


def service_day_origin(d: date) -> datetime:
    """GTFS service-day origin: noon minus 12 h, local time (DST-safe). Returned in UTC: aware
    datetime arithmetic in Python is wall-clock, so subtract in UTC."""
    noon = datetime(d.year, d.month, d.day, 12, tzinfo=PARIS)
    return noon.astimezone(UTC) - timedelta(hours=12)
