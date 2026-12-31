"""Plain data holders for rate curves."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

COMPOUNDING = ("annual", "continuous")
SOURCES = ("live", "daily")
STATUSES = ("ok", "stale", "failed")


@dataclass(frozen=True)
class CurveDef:
    """Which LSEG curve to get for a currency, and how to read it."""
    currency: str
    label: str
    ric_pattern: str                      # "{tenor}" is replaced by each tenor, e.g. USDSROIS{tenor}Z=R
    tenors: tuple[str, ...]
    quote_field: str = "PRIMACT_1"        # live yield, %
    history_field: str = "ZERO_YLD1"      # the same yield in LSEG's daily history
    compounding: str = "annual"           # one of COMPOUNDING; see lseg_curve.zero_rate for the day count
    timezone: str = "America/New_York"
    days: int = 31                        # bitmask Mon=1 .. Sun=64, for the schedule
    enabled: bool = True
    is_default: bool = True               # the curve its currency uses
    curve_id: int | None = None

    @property
    def name(self) -> str:
        return f"{self.currency} {self.label}"

    def ric(self, tenor: str) -> str:
        return self.ric_pattern.replace("{tenor}", tenor)


@dataclass(frozen=True)
class CurvePoint:
    tenor: str
    maturity: date
    tenor_years: float                    # (maturity - curve date) / 365
    quote: float                          # as LSEG gives it, %
    zero_rate: float                      # continuously compounded, decimal


@dataclass(frozen=True)
class SpreadMark:
    """A discounting spread over the curve, as marked by the user."""
    currency: str
    clearing_house: str
    applies_from: datetime                # same clock as snapshots.snapshot_ts
    points: tuple[tuple[float, float], ...]   # (years, spread), one point = flat
    entered_ts: datetime | None = None
    note: str | None = None
    mark_id: int | None = None


@dataclass(frozen=True)
class CurveSnap:
    snap_ts: datetime                     # same clock as snapshots.snapshot_ts
    value_date: date | None               # the date LSEG's values are for
    source: str                           # one of SOURCES
    status: str                           # one of STATUSES; only ok snaps are ever used
    points: tuple[CurvePoint, ...] = ()
    reason: str | None = None
    origin: str = "manual"                # manual | schedule | backfill
    snap_id: int | None = None
    curve_id: int | None = None
