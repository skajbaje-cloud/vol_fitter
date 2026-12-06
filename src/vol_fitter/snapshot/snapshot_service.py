"""Orchestrates one point-in-time snapshot from any market data source.

universe -> std-dev window -> carry snap batch -> window batches.

Window is z = ln(K/S) / (vol * sqrt(T)); keeps calls/puts within their own
configured z-range around spot, then caps to MAX_SNAP options by dropping whole
expiries from the back. The carry snap (snapshot/carry_snap.py) is taken first, in
one batch; the window follows in as many batches as the source needs (one for
LSEG, ~100-contract batches for IBKR). Every batch carries the underlying, so each
has its own spot, and snapshot_ts is the market time of the carry snap.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.snapshot.carry_snap import pick_carry, plan_batches
from vol_fitter.snapshot.expiry_filter import filter_expiries, monthly_rule
from vol_fitter.snapshot.models import BatchMeta, SnapResult, SnapshotMeta
from vol_fitter.snapshot.sources.base import MarketDataSource, NameSpec, QuoteBatch
from vol_fitter.snapshot.universe_cache import UniverseCache

logger = get_logger(__name__)


class EmptySnapshotError(RuntimeError):
    """Nothing left to snap; raised before anything is stored so the job shows as failed."""


QUOTE_COLUMNS = ["instrument", "strike", "expiry_date", "T", "is_call", "bid", "ask", "batch_no"]


def _two_sided(q: pd.DataFrame) -> pd.Series:
    return q["bid"].notna() & q["ask"].notna() & (q["ask"] > 0) & (q["bid"] > 0)


class SnapshotService:
    def __init__(
        self,
        source: MarketDataSource,
        universe_cache: UniverseCache,
        underlying: str | NameSpec,
        call_sd_window: tuple[float, float] = config.CALL_SD_WINDOW,
        put_sd_window: tuple[float, float] = config.PUT_SD_WINDOW,
        max_snap: int = config.MAX_SNAP,
        expiry_filter: str = "all",
        timezone: str | None = None,          # the name's exchange zone; picks the market's monthly rule
        carry_options: int = config.CARRY_SNAP_OPTIONS,
    ):
        self.source = source
        self.universe_cache = universe_cache
        self.spec = underlying if isinstance(underlying, NameSpec) else NameSpec(name=underlying, timezone=timezone)
        self.underlying = self.spec.name
        self.call_sd_window = call_sd_window
        self.put_sd_window = put_sd_window
        self.max_snap = max_snap
        self.expiry_filter = expiry_filter
        self.timezone = timezone
        self.carry_options = carry_options

    def snap(self) -> SnapResult:
        t0 = time.time()
        full = self.universe_cache.load()
        universe = filter_expiries(full, self.expiry_filter, self.timezone)
        if universe.empty:
            n = full["EXPIR_DATE"].nunique()
            raise EmptySnapshotError(
                f"{self.underlying}: expiry filter '{self.expiry_filter}' ({monthly_rule(self.timezone)[0]} for "
                f"{self.timezone or 'default market'}) kept 0 of {n} listed expiries" if n else
                f"{self.underlying}: the option chain lists no expiries")
        spot0, vol = self.source.spot_and_vol(self.spec)
        capped = self._cap(self._in_window(universe, spot0, vol))
        if capped.empty:
            raise EmptySnapshotError(
                f"{self.underlying}: no options inside the strike window (spot {spot0:,.2f}, vol {vol:.1%})")
        carry_rows = pick_carry(universe, spot0, min(self.carry_options, self.source.max_batch))
        window_batches = plan_batches(capped, spot0, self.source.max_batch)
        logger.info("%s via %s: spot %.2f, vol %.1f%%: universe %d -> window %d options, %d expiries, "
                    "%d window batches; carry snap %d options", self.underlying, self.source.kind, spot0, vol * 100,
                    len(universe), len(capped), capped["EXPIR_DATE"].nunique(), len(window_batches), len(carry_rows))

        carry_batch = self.source.quotes(self.spec, carry_rows)
        taken = [self.source.quotes(self.spec, rows) for rows in window_batches]
        carry_spot = carry_batch.spot if carry_batch.spot is not None else spot0   # no last trade: fallback spot

        carry = self._frame(carry_rows, carry_batch, 0)
        frames, batches = [], [self._batch_meta(0, "carry", carry_batch, carry)]
        for no, (rows, batch) in enumerate(zip(window_batches, taken), start=1):
            frame = self._frame(rows, batch, no)
            frames.append(frame)
            batches.append(self._batch_meta(no, "window", batch, frame))
        quotes = pd.concat(frames, ignore_index=True)
        two_sided = float(_two_sided(quotes).mean()) if len(quotes) else 0.0

        meta = SnapshotMeta(
            name=self.underlying,
            # Whole seconds: MySQL DATETIME rounds fractions, which would make the
            # stored timestamp differ from the one reported back to callers.
            snapshot_ts=carry_batch.effective_ts.floor("s"),
            spot=float(carry_spot),
            universe_size=len(universe),
            window_size=len(quotes),
            snap_duration_sec=time.time() - t0,
            status="ok",
            window_vol=vol,
            source=self.source.kind,
            quote_delay_sec=int(carry_batch.delay_sec),
            two_sided_share=two_sided,
        )
        return SnapResult(quotes=quotes, carry=carry, batches=batches, meta=meta)

    @staticmethod
    def _frame(rows: pd.DataFrame, batch: QuoteBatch, batch_no: int) -> pd.DataFrame:
        df = rows.merge(batch.quotes[["Instrument", "BID", "ASK"]], on="Instrument")
        df = df.rename(columns={"Instrument": "instrument", "STRIKE_PRC": "strike", "EXPIR_DATE": "expiry_date",
                                "BID": "bid", "ASK": "ask"})
        df["batch_no"] = batch_no
        df["expiry_date"] = pd.to_datetime(df["expiry_date"]).dt.date
        for col in ("bid", "ask"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        return df[QUOTE_COLUMNS].reset_index(drop=True)

    @staticmethod
    def _batch_meta(no: int, kind: str, batch: QuoteBatch, frame: pd.DataFrame) -> BatchMeta:
        return BatchMeta(batch_no=no, kind=kind, wall_ts=batch.wall_ts.floor("s").to_pydatetime(),
                         effective_ts=batch.effective_ts.floor("s").to_pydatetime(),
                         spot=batch.spot, n_contracts=len(frame),
                         n_two_sided=int(_two_sided(frame).sum()))

    def _in_window(self, universe: pd.DataFrame, spot: float, vol: float) -> pd.DataFrame:
        z = np.log(universe["STRIKE_PRC"] / spot) / (vol * np.sqrt(universe["T"]))
        lo = np.where(universe["is_call"], self.call_sd_window[0], self.put_sd_window[0])
        hi = np.where(universe["is_call"], self.call_sd_window[1], self.put_sd_window[1])
        return universe[(z >= lo) & (z <= hi)]

    def _cap(self, windowed: pd.DataFrame) -> pd.DataFrame:
        counts = windowed.groupby("EXPIR_DATE").size().sort_index()
        keep = counts[counts.cumsum() <= self.max_snap - 1].index  # -1 for the underlying itself
        dropped = len(counts) - len(keep)
        if dropped:
            logger.warning("over %d RICs; dropped last %d expiries", self.max_snap, dropped)
        return windowed[windowed["EXPIR_DATE"].isin(keep)]
