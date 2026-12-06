"""LSEG Workspace as a market data source (lseg.data through LsegClient)."""
from __future__ import annotations

import pandas as pd

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.snapshot.lseg_client import LsegClient
from vol_fitter.snapshot.sources.base import UNIVERSE_COLUMNS, NameSpec, QuoteBatch

logger = get_logger(__name__)

_SPOT_FIELDS = ("TRDPRC_1", "CF_LAST", "HST_CLOSE")    # first one that has a value is the spot
_PRICE_FIELDS = ["BID", "ASK", "TRDPRC_1"]


class LsegSource:
    kind = "lseg"

    def __init__(self, client: LsegClient | None = None, vol_field: str = config.VOL_FIELD,
                 max_snap: int = config.MAX_SNAP):
        self._own = client is None                # a client handed in is opened and closed by its owner
        self.client = client or LsegClient()
        self.vol_field = vol_field
        self.max_snap = max_snap
        self.max_batch = max_snap - 1             # -1 for the underlying itself

    def __enter__(self) -> "LsegSource":
        if self._own:
            self.client.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._own:
            self.client.close()

    def universe_key(self, spec: NameSpec) -> str:
        return f"{spec.name}_{spec.chain_ric}"      # the cache's original naming, so existing files stay valid

    def universe(self, spec: NameSpec) -> pd.DataFrame:
        rics = self.client.expand_chain(spec.chain_ric)
        logger.info("downloading universe for %s: %d RICs", spec.name, len(rics))
        fields = ["STRIKE_PRC", "EXPIR_DATE", "PUTCALLIND", "UNDERLYING"]
        frames = [self.client.get_with_retry(rics[i: i + self.max_snap], fields)
                  for i in range(0, len(rics), self.max_snap)]
        universe = pd.concat(frames, ignore_index=True).dropna(subset=["STRIKE_PRC", "EXPIR_DATE"])
        return universe.reindex(columns=UNIVERSE_COLUMNS)

    def spot_and_vol(self, spec: NameSpec) -> tuple[float, float]:
        # A last price and a realized-vol content field, both requestable on the underlying's own RIC, so this
        # works the same for an index, an ETF or a single stock. TR.* fields come back under a display name
        # ("Volatility - 40 days"), not their code, so the vol column is found by elimination. Some indices
        # (.N225 out of hours) leave TRDPRC_1 empty: fall back to the composite last, then the previous close.
        d = self.client.get_with_retry([spec.name], [*_SPOT_FIELDS, self.vol_field])
        vol_col = next(c for c in d.columns if c not in ("Instrument", *_SPOT_FIELDS))
        spot = None
        for field in _SPOT_FIELDS:
            if field in d.columns and pd.notna(d.loc[0, field]):
                spot = d.loc[0, field]
                if field != _SPOT_FIELDS[0]:
                    logger.info("%s: no last trade, spot taken from %s", spec.name, field)
                break
        vol = d.loc[0, vol_col]
        if pd.isna(spot) or pd.isna(vol):
            raise RuntimeError(f"missing spot ({spot}) or vol ({vol}) for {spec.name}")
        return float(spot), float(vol) / 100.0    # TR.Volatility40D is a percentage (18.2 for 18.2%)

    def quotes(self, spec: NameSpec, rows: pd.DataFrame) -> QuoteBatch:
        d = self.client.get_with_retry([spec.name] + rows["Instrument"].tolist(), _PRICE_FIELDS)
        wall_ts = pd.Timestamp.now()
        # Some venues (Osaka) return prices as text; arithmetic on those concatenates strings downstream.
        for col in _PRICE_FIELDS:
            d[col] = pd.to_numeric(d[col], errors="coerce")
        last = d.loc[d["Instrument"] == spec.name, "TRDPRC_1"]
        spot = float(last.iloc[0]) if len(last) and pd.notna(last.iloc[0]) else None
        quotes = d.loc[d["Instrument"] != spec.name, ["Instrument", "BID", "ASK"]].reset_index(drop=True)
        return QuoteBatch(quotes=quotes, spot=spot, wall_ts=wall_ts, delay_sec=0)
