"""What every market data source (LSEG, IBKR) provides to the snapshot pipeline.

Universe frames use one shared set of columns, whichever source built them (LSEG's
names, kept so existing cache files and code read unchanged):
    Instrument, STRIKE_PRC, EXPIR_DATE, PUTCALLIND ("CALL"/"PUT"...), UNDERLYING
A source may add its own columns (IBKR adds con_id and exchange) and gets its rows
back in quotes(), so it can find the contracts again.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import pandas as pd

UNIVERSE_COLUMNS = ["Instrument", "STRIKE_PRC", "EXPIR_DATE", "PUTCALLIND", "UNDERLYING"]
QUOTE_COLUMNS = ["Instrument", "BID", "ASK"]


class SourceUnavailableError(RuntimeError):
    """The source can't be reached at all (no session / no gateway), so no request can be made."""


@dataclass(frozen=True)
class NameSpec:
    """One underlying as each source needs it."""
    name: str                          # the RIC: the name's identity everywhere in vol_fitter
    chain_ric: str | None = None       # LSEG option chain
    timezone: str | None = None
    ib_contract: dict | None = None    # IBKR underlying + option listing (see snapshot/ib_mapping.py)


@dataclass(frozen=True)
class QuoteBatch:
    """Quotes for one request batch, all live at the same moment."""
    quotes: pd.DataFrame               # QUOTE_COLUMNS, prices numeric (NaN when missing)
    spot: float | None                 # the underlying's last price in this batch, None if it has none
    wall_ts: pd.Timestamp              # when the batch was read
    delay_sec: int = 0                 # how far the quotes lag the market (delayed data)

    @property
    def effective_ts(self) -> pd.Timestamp:
        """The market time the quotes show."""
        return self.wall_ts - pd.Timedelta(seconds=self.delay_sec)


class MarketDataSource(Protocol):
    kind: str                          # "lseg" | "ibkr"
    max_batch: int                     # options per quotes() call (the underlying comes on top)

    def __enter__(self) -> "MarketDataSource": ...

    def __exit__(self, exc_type, exc, tb) -> None: ...

    def universe(self, spec: NameSpec) -> pd.DataFrame:
        """Every listed option of the name, UNIVERSE_COLUMNS (+ source extras)."""

    def universe_key(self, spec: NameSpec) -> str:
        """Identifies the listing a universe was built from, for the cache file name."""

    def spot_and_vol(self, spec: NameSpec) -> tuple[float, float]:
        """Spot and a vol (fraction) to size the strike window."""

    def quotes(self, spec: NameSpec, rows: pd.DataFrame) -> QuoteBatch:
        """Bid/ask for `rows` (universe rows, at most max_batch) and the underlying, in one go."""
