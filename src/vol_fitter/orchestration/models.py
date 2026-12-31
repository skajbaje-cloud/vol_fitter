"""Plain data holders for end-to-end runs that span snapshot, pricing and db."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from vol_fitter.carry.marked import MarkedCarry
from vol_fitter.db.models import NameRecord
from vol_fitter.etf.grid import MonthlyFit
from vol_fitter.etf.parent import ParentMonth
from vol_fitter.etf.strategy import Strategy


@dataclass(frozen=True)
class ExpiryFitSummary:
    expiry_date: date
    status: str
    params: tuple[float, ...]            # sigma_atm, skew, kappa_put, kappa_call
    n_quotes: int
    pct_inside: float | None             # None: no quotes (a coupled name's modelled surface)
    n_outliers: int
    n_model_miss: int
    anchor_snapshot_ts: datetime | None  # previous fit used as warm start / anchor
    anchor_lambda: float
    flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FitRunResult:
    name: str
    snapshot_ts: datetime
    expiries: list[ExpiryFitSummary]
    n_quotes: int
    duration_sec: float


@dataclass(frozen=True)
class SnapshotRunResult:
    name: str
    snapshot_ts: datetime
    spot: float
    window_vol: float | None
    universe_size: int
    window_size: int
    n_quotes: int
    n_maturities: int
    duration_sec: float


@dataclass(frozen=True)
class RateRunResult:
    curve_id: int
    name: str                            # e.g. "USD SOFR"
    mode: str                            # snap | backfill
    status: str                          # ok | stale | failed: only ok curves are used
    duration_sec: float
    n_stored: int = 0
    n_already: int = 0                   # backfill: days that were stored before
    reason: str | None = None            # why a snap isn't usable, or the days a backfill left out
    snap_id: int | None = None
    snap_ts: datetime | None = None


@dataclass(frozen=True)
class ClosesResult:
    last_session: date                   # the newest session whose close is out
    missing: list[str]                   # names LSEG gave no close for on it
    n_stored: int
    duration_sec: float


@dataclass
class CoupledInputs:
    """Everything a coupled run starts from, as far as it could be read, and what holds it (coupled_inputs.py)."""
    rec: NameRecord
    parent: NameRecord | None = None
    strategy: Strategy | None = None
    last_session: date | None = None     # the newest session whose close is out
    close_date: date | None = None       # the newest session both names have a stored close for: the run starts there
    fund_close: float | None = None
    parent_close: float | None = None
    parent_ts: datetime | None = None    # the parent fit it is coupled to
    months: list[ParentMonth] = field(default_factory=list)      # that fit's monthlies after the close
    missing: list[date] = field(default_factory=list)            # sales the script should list and doesn't
    fund_carry: MarkedCarry | None = None
    parent_carry: MarkedCarry | None = None
    surface: list[date] = field(default_factory=list)            # where the fund's surface is read
    trades: list[date] = field(default_factory=list)             # the sales to simulate
    nodes: list[date] = field(default_factory=list)              # every date the paths need
    fits: list[MonthlyFit] = field(default_factory=list)         # the parent's monthlies to simulate on, from the close
    holds: list[str] = field(default_factory=list)               # why it can't run; empty: it can
    notes: list[str] = field(default_factory=list)               # worth knowing, doesn't stop it
