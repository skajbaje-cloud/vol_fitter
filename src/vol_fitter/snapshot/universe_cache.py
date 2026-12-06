"""Timestamped CSV cache of a chain's strike/expiry/put-call universe.

Rebuilt from the market data source whenever missing or older than
max_age_days; otherwise loaded straight from disk, since the universe (which
strikes/expiries exist) changes far less often than prices do. Each source
keeps its own files (instrument ids differ: RICs vs IBKR local symbols).
"""
from __future__ import annotations

import glob
import re
from pathlib import Path

import pandas as pd

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing.business_time import market_today, year_fraction
from vol_fitter.snapshot.sources.base import MarketDataSource, NameSpec

logger = get_logger(__name__)

_TS_FMT = "%Y%m%d_%H%M"


class UniverseCache:
    def __init__(
        self,
        source: MarketDataSource,
        spec: NameSpec,
        cache_dir: Path | None = None,     # None = config.UNIVERSE_CACHE_DIR
        max_age_days: int = config.UNIVERSE_MAX_AGE_DAYS,
    ):
        self.source = source
        self.spec = spec
        self.name = spec.name
        self.cache_dir = cache_dir or config.UNIVERSE_CACHE_DIR
        self.max_age = pd.Timedelta(days=max_age_days)
        self.timezone = spec.timezone      # exchange zone: picks the holiday calendar for T
        # Keyed by source, name and listing, so switching a name's chain (or IBKR mapping) never reuses a universe.
        self._safe_name = re.sub(r"[^A-Za-z0-9]+", "", source.universe_key(spec)) or "universe"

    def load(self) -> pd.DataFrame:
        path, ts = self._latest_file()
        universe = None
        if path is not None and pd.Timestamp.now() - ts <= self.max_age:
            universe = self._read(path, pd.Timestamp.now() - ts)
        if universe is None:
            universe = self._build()

        universe["EXPIR_DATE"] = pd.to_datetime(universe["EXPIR_DATE"])
        universe["is_call"] = universe["PUTCALLIND"].astype(str).str.upper().str.startswith("C")
        today = market_today(self.timezone)
        universe = universe[universe["EXPIR_DATE"] >= pd.Timestamp(today)].copy()
        universe["T"] = year_fraction(today, universe["EXPIR_DATE"], self.timezone)
        return universe

    def _latest_file(self) -> tuple[Path | None, pd.Timestamp | None]:
        pattern = str(self.cache_dir / f"universe_{self._safe_name}_*.csv")
        files = sorted(glob.glob(pattern))
        if not files:
            return None, None
        path = Path(files[-1])
        ts_str = path.stem[len(f"universe_{self._safe_name}_"):]
        return path, pd.to_datetime(ts_str, format=_TS_FMT)

    @staticmethod
    def _read(path: Path, age: pd.Timedelta) -> pd.DataFrame | None:
        """The cached universe, or None (so it gets rebuilt) when the file can't be read."""
        try:
            universe = pd.read_csv(path)
        except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
            logger.warning("cached universe %s unreadable (%s); rebuilding it", path, exc)
            return None
        logger.info("using cached universe %s (age %s)", path, age)
        return universe

    def _build(self) -> pd.DataFrame:
        universe = self.source.universe(self.spec)

        path = self.cache_dir / f"universe_{self._safe_name}_{pd.Timestamp.now():{_TS_FMT}}.csv"
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            universe.to_csv(path, index=False)
            logger.info("saved universe cache %s (%d rows)", path, len(universe))
        except OSError as exc:  # the cache is an optimisation; a snapshot never fails over it
            logger.warning("could not save universe cache %s (%s); continuing without it", path, exc)
        return universe
