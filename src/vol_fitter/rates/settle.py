"""Settlement dates and the market-date clock rates run on.

Rates, repo and dividends accrue between settlement dates, not trade dates:

    settle(d) = the next US settlement day after d (T+1)
    tau(T)    = (settle(T) - settle(t0)) / 365

A US settlement day is an NYSE session that isn't a bank holiday: Columbus Day and Veterans Day are
sessions with no settlement.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np

from vol_fitter.pricing.business_time import trading_sessions

NEW_YORK = "America/New_York"
_ONE = np.timedelta64(1, "D")


def to_market(ts: datetime, timezone: str, machine_tz: str | None = None) -> datetime:
    """A naive machine-clock time (how snapshots are stamped) as naive wall-clock time in `timezone`."""
    aware = ts.replace(tzinfo=ZoneInfo(machine_tz)) if machine_tz else ts.astimezone()
    return aware.astimezone(ZoneInfo(timezone)).replace(tzinfo=None)


def from_market(ts: datetime, timezone: str, machine_tz: str | None = None) -> datetime:
    """The reverse of to_market."""
    aware = ts.replace(tzinfo=ZoneInfo(timezone))
    return aware.astimezone(ZoneInfo(machine_tz) if machine_tz else None).replace(tzinfo=None)


def bank_holidays(year: int) -> tuple[date, date]:
    """Columbus Day (second Monday of October) and Veterans Day (11 Nov, kept on Monday if a Sunday)."""
    oct1 = date(year, 10, 1)
    columbus = oct1 + timedelta(days=(-oct1.weekday()) % 7 + 7)
    veterans = date(year, 11, 11)
    return columbus, veterans + timedelta(days=1) if veterans.weekday() == 6 else veterans


@lru_cache(maxsize=1)
def settlement_days() -> np.ndarray:
    sessions = trading_sessions("XNYS")
    years = range(int(str(sessions[0])[:4]), int(str(sessions[-1])[:4]) + 1)
    off = np.array([d for y in years for d in bank_holidays(y)], dtype="datetime64[D]")
    return sessions[~np.isin(sessions, off)]


class SettleClock:
    def __init__(self, timezone: str = NEW_YORK, machine_tz: str | None = None):
        self.timezone = timezone
        self.machine_tz = machine_tz      # None: this machine's own zone

    def market_date(self, snapshot_ts: datetime) -> date:
        """The trade date t0 of a snapshot: 15:15 in New York is already the next day on a Hong Kong clock."""
        return to_market(snapshot_ts, self.timezone, self.machine_tz).date()

    @staticmethod
    def settle(d: date) -> date:
        days = settlement_days()
        i = int(np.searchsorted(days, np.datetime64(d, "D"), side="right"))
        if i >= len(days):
            raise ValueError(f"no settlement day known after {d}")
        return days[i].astype(object)

    def tau(self, d: date, t0: date) -> float:
        return (self.settle(d) - self.settle(t0)).days / 365.0
