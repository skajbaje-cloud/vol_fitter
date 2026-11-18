"""Time to expiry in business years, from the name's exchange holiday calendar.

    T = (trading sessions in (asof, expiry]) / (that market's sessions per year)

`asof` is today's date in the market's own zone. Today itself isn't counted and
the expiry day is, with a one-session floor so an expiring option still has T > 0.

Sessions per year is a fixed constant per market: the mean session count over
the whole years the calendar covers, so T doesn't jump at year-ends. Weighted variance time
later is the same count with weights in place of the 1-per-session used here.

The market comes from the name's IANA time zone (the same key the monthly-expiry
rule uses). A zone with no calendar mapped counts Mon-Fri, holidays ignored.
"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)

CALENDAR_START = "2015-01-02"
CALENDAR_END = "2049-12-30"           # past a calendar's last session, Mon-Fri is counted instead
WEEKDAY_CALENDAR = "weekdays"

# Exchange time zone -> exchange_calendars code for where the options list.
ZONE_CALENDARS: dict[str, str] = {
    "America/New_York": "XNYS",
    "America/Chicago": "XNYS",
    "Europe/Berlin": "XEUR",       # Eurex: STOXX50E, DAX, German single stocks
    "Europe/Zurich": "XEUR",
    "Europe/London": "XLON",
    "Europe/Paris": "XPAR",
    "Europe/Amsterdam": "XAMS",
    "Europe/Brussels": "XBRU",
    "Europe/Rome": "XMIL",
    "Europe/Madrid": "XMAD",
    "Asia/Tokyo": "XTKS",
    "Asia/Seoul": "XKRX",
    "Asia/Hong_Kong": "XHKG",
    "Asia/Taipei": "XTAI",
    "Asia/Kolkata": "XBOM",
    "Australia/Sydney": "XASX",
}


@lru_cache(maxsize=None)
def calendar_code(timezone: str | None) -> str:
    code = ZONE_CALENDARS.get(timezone or "")
    if code is None:
        logger.warning("no exchange calendar for zone %r; business days are Mon-Fri with no holidays", timezone)
        return WEEKDAY_CALENDAR
    return code


@lru_cache(maxsize=None)
def trading_sessions(code: str) -> np.ndarray:
    """Sorted session dates (datetime64[D]) for a calendar code over the full range."""
    if code == WEEKDAY_CALENDAR:
        days = pd.bdate_range(CALENDAR_START, CALENDAR_END)
    else:
        import exchange_calendars as xc
        try:
            days = xc.get_calendar(code, start=CALENDAR_START, end=CALENDAR_END).sessions
        except ValueError:   # holidays recorded only a short way ahead (e.g. XBOM): take what the calendar has
            days = xc.get_calendar(code, start=CALENDAR_START).sessions
            logger.warning("%s holidays end %s; Mon-Fri counted beyond that", code, days[-1].date())
    return np.asarray(days.values, dtype="datetime64[D]")


@lru_cache(maxsize=None)
def sessions_per_year(code: str) -> float:
    years = pd.DatetimeIndex(trading_sessions(code)).year
    whole = (years > years.min()) & (years < years.max())   # drop the partial first and last years
    return float(whole.sum()) / (years.max() - years.min() - 1)


def market_today(timezone: str | None) -> date:
    """Today's date where the market is (machine date if the zone is unknown)."""
    try:
        return datetime.now(ZoneInfo(timezone)).date() if timezone else date.today()
    except (KeyError, ValueError):
        return date.today()


def sessions_between(code: str, asof: date, expiries) -> np.ndarray:
    """Trading sessions in (asof, expiry] for each expiry; Mon-Fri past the calendar's end."""
    sessions = trading_sessions(code)
    a = np.datetime64(asof, "D")
    e = np.asarray(pd.to_datetime(pd.Series(expiries)).values, dtype="datetime64[D]")
    last, one = sessions[-1], np.timedelta64(1, "D")
    inside = np.minimum(e, last)
    n = np.searchsorted(sessions, inside, side="right") - np.searchsorted(sessions, a, side="right")
    beyond = e > last
    if beyond.any():
        n = n + np.where(beyond, np.busday_count(last + one, np.where(beyond, e, last) + one), 0)
    return np.maximum(n, 0)


def year_fraction(asof: date, expiries, timezone: str | None) -> np.ndarray:
    """Business-year time to each expiry for the market of `timezone`, floored at one session."""
    code = calendar_code(timezone)
    n = sessions_between(code, asof, expiries)
    return np.maximum(n, 1) / sessions_per_year(code)
