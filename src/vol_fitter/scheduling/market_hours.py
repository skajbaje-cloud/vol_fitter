"""Is the exchange open at a scheduled snap time? Asked of the holiday calendar, not of LSEG.

One look-up per exchange and instant, however many names are due then. Holidays, early closes, late opens and the lunch
break all count as closed. The hours are the stock market's: Hong Kong's index options trade a little longer than its
stocks on a half-day. A closure announced at short notice isn't in the calendar, so names are snapped through it, as they
are where there is no calendar at all.
"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas as pd

from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing.business_time import WEEKDAY_CALENDAR, calendar_code
from vol_fitter.scheduling.clock import UTC, firings_between
from vol_fitter.scheduling.models import Firing, ScheduleEntry

logger = get_logger(__name__)


def closed_reason(timezone: str | None, at_utc: datetime) -> str | None:
    """Why the exchange of `timezone` is closed at a naive UTC instant; None if it is open, or has no calendar."""
    code = calendar_code(timezone)
    return None if code == WEEKDAY_CALENDAR else _closed_reason(code, timezone, at_utc)


def open_firings(entry: ScheduleEntry, start_utc: datetime, end_utc: datetime) -> list[Firing]:
    """clock.firings_between without the ones the exchange is closed for."""
    return [f for f in firings_between(entry, start_utc, end_utc) if closed_reason(entry.timezone, f.fire_utc) is None]


@lru_cache(maxsize=1024)
def _closed_reason(code: str, timezone: str, at_utc: datetime) -> str | None:
    at = pd.Timestamp(at_utc.replace(tzinfo=UTC))
    zone = ZoneInfo(timezone)
    day = pd.Timestamp(at.tz_convert(zone).date())
    cal = _calendar(code, day.year)
    if cal is None:
        return None
    if not cal.is_session(day):
        return "exchange closed all day"
    clock = lambda ts: f"{ts.tz_convert(zone):%H:%M}"
    opens, closes = cal.session_open(day), cal.session_close(day)
    if at < opens:
        return f"exchange opens at {clock(opens)}"
    if at >= closes:
        return f"exchange closed at {clock(closes)}"
    if cal.session_has_break(day):
        start, end = cal.session_break_start(day), cal.session_break_end(day)
        if start <= at < end:
            return f"exchange on its break, {clock(start)} to {clock(end)}"
    return None


@lru_cache(maxsize=32)
def _calendar(code: str, year: int):
    """An exchange's sessions around one year; None if its holidays aren't recorded that far. Two weeks more on each side:
    a calendar refuses dates before its first session or after its last, and Jan 1 and Dec 31 are often neither."""
    import exchange_calendars as xc
    try:
        return xc.get_calendar(code, start=date(year - 1, 12, 15).isoformat(), end=date(year + 1, 1, 15).isoformat())
    except ValueError as exc:
        logger.warning("no %s holidays for %d, so its snaps run on every scheduled day: %s", code, year, exc)
        return None
