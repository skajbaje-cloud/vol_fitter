"""Plain data holders for the snapshot library.

The universe and the windowed quote set are bulk, DataFrame-shaped data
(thousands of rows); Quote/UniverseEntry exist for single-row convenience
and tests. SnapshotMeta is genuinely one row per snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class UniverseEntry:
    instrument: str
    strike: float
    expiry_date: date
    is_call: bool


@dataclass(frozen=True)
class Quote:
    instrument: str
    strike: float
    expiry_date: date
    T: float
    is_call: bool
    bid: float
    ask: float


@dataclass(frozen=True)
class SnapshotMeta:
    name: str
    snapshot_ts: datetime
    spot: float
    universe_size: int
    window_size: int
    snap_duration_sec: float
    status: str = "ok"
    window_vol: float | None = None  # the realized vol used to size the std-dev window
    source: str = "lseg"             # lseg | ibkr
    quote_delay_sec: int = 0         # delayed data: snapshot_ts is the market time, wall clock minus this
    two_sided_share: float | None = None   # share of the window quoted on both sides
    fallback_reason: str | None = None     # why an earlier source in the order was passed over


@dataclass(frozen=True)
class BatchMeta:
    """One request batch: every quote in it is from the same moment."""
    batch_no: int                    # 0 = carry snap, 1.. = window batches in the order taken
    kind: str                        # carry | window
    wall_ts: datetime
    effective_ts: datetime           # the market time the quotes show
    spot: float | None
    n_contracts: int
    n_two_sided: int


@dataclass(frozen=True)
class SnapResult:
    """One snapshot: the strike window, the carry snap, and how they were batched."""
    quotes: "pd.DataFrame"           # window: instrument, strike, expiry_date, T, is_call, bid, ask, batch_no
    carry: "pd.DataFrame"            # carry snap, same columns (batch_no 0)
    batches: list[BatchMeta]
    meta: SnapshotMeta


@dataclass(frozen=True)
class ChainCandidate:
    chain_ric: str
    title: str
    preferred: bool = False   # best guess at the underlying's main listed-option chain


@dataclass(frozen=True)
class NameLookupResult:
    """What LSEG knows about a typed RIC, before anything is written to the database."""
    ric: str
    found: bool
    display_name: str | None = None
    spot: float | None = None
    currency: str | None = None
    vol: float | None = None                      # TR.Volatility40D as a fraction
    candidates: list[ChainCandidate] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True)
class ChainCheck:
    """Contents of a chain after full expansion (slow for big chains; warms the universe cache)."""
    name: str
    chain_ric: str
    n_options: int
    n_expiries: int
    first_expiry: date | None
    last_expiry: date | None
    strike_min: float | None
    strike_max: float | None
    underlying_match: float | None   # share of options whose UNDERLYING is this name (None if not reported)
    duration_sec: float
