"""A stored snapshot repriced as American options, on the dividends and repo contributed for the name.

Forwards come from the snapshot's own quotes (american/forwards.py), discounting from SOFR and the marked spread, and
vols from the tree. Nothing is written back, and anything missing is an error: a fit never falls back to European.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from datetime import date, datetime

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.american.forwards import ForwardSolver, pair_quotes
from vol_fitter.american.models import AmericanError, AmericanSnap, ExpiryForward
from vol_fitter.american.vols import AmericanVols
from vol_fitter.db.models import NameRecord
from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing.black76_pricer import Black76Pricer
from vol_fitter.rates.market import NoCurveError, snap_rates

logger = get_logger(__name__)

GREEKS = ("delta", "gamma", "vega", "theta", "rho")
_CACHE: OrderedDict[tuple, AmericanSnap] = OrderedDict()          # a snapshot's quotes never change; a new mark is a new key
_LOCK = threading.Lock()


def american_snap(repo, rec: NameRecord, snapshot_ts: datetime) -> AmericanSnap:
    if not rec.currency:
        raise AmericanError(f"{rec.name} needs a currency to be priced as American. Set it on the Underlyings tab.")
    snapshot_ts = pd.Timestamp(snapshot_ts).to_pydatetime()
    try:
        rates = snap_rates(repo, rec.currency, snapshot_ts)
    except NoCurveError as exc:
        raise AmericanError(f"{rec.name} can't be priced as American: {exc}") from exc
    if rates.mark is None:
        raise AmericanError(f"{rec.name} can't be priced as American: no {rec.currency} discounting spread is marked for that time. Mark it on the Rates tab.")
    mark = repo.carry_mark_in_force(rec.name_id, snapshot_ts)
    if mark is None:
        raise AmericanError(f"No dividends and repo are contributed for {rec.name} by {snapshot_ts:%d %b %H:%M}. "
                            "Contribute them on the Dividends tab, or force the European pricer.")
    key = (rec.name_id, snapshot_ts, mark.mark_id, rates.snap.snap_id, rates.mark.mark_id)
    with _LOCK:                                                   # a second request for the same snapshot waits for the first
        if key not in _CACHE:
            t0 = time.time()
            quotes = repo.fetch_quotes(rec.name_id, snapshot_ts)
            level, expiries = _forwards(rec.name, quotes, rates.view, mark)
            _CACHE[key] = AmericanSnap(price(quotes, expiries), level, expiries, mark.mark_id)
            logger.info("%s @ %s priced as American in %.1fs: %d expiries, level %.2f, mark %s", rec.name, snapshot_ts,
                        time.time() - t0, len(expiries), level, mark.mark_id)
            while len(_CACHE) > config.AMERICAN_SNAPS_KEPT:
                _CACHE.popitem(last=False)
        _CACHE.move_to_end(key)
        return _CACHE[key]


def _forwards(name: str, quotes: pd.DataFrame, view, mark) -> tuple[float, dict[date, ExpiryForward]]:
    pairs = [p for p in pair_quotes(quotes) if p.expiry >= view.t0]
    if not pairs:
        raise AmericanError(f"{name} has no expiry with {config.AMERICAN_MIN_PAIRS} strikes quoted two-sided on both the call and the put.")
    T = {pd.Timestamp(e).date(): float(t) for e, t in quotes.groupby("expiry_date")["T"].first().items()}
    return ForwardSolver(view, [(d.ex_date, d.amount) for d in mark.divs], mark.repo, T).solve(pairs)


def price(quotes: pd.DataFrame, expiries: dict[date, ExpiryForward]) -> pd.DataFrame:
    """quotes with IVs and greeks recomputed; NaN for an expiry with no forward. Vols are quoted on the stored business
    time T. Greeks are Black-76 at the American vol: the smile is written on that delta."""
    out = quotes.copy()
    cols = ["bid_iv", "ask_iv", *(f"{s}_{g}" for s in ("bid", "ask") for g in GREEKS)]
    out[cols] = np.nan
    days = pd.to_datetime(out["expiry_date"]).dt.date.to_numpy()
    for e, x in expiries.items():
        i = np.flatnonzero(days == e)
        q, vols = out.iloc[i], AmericanVols(x.tree)
        K, is_call, T = q["strike"].to_numpy(float), q["is_call"].astype(bool).to_numpy(), float(q["T"].iloc[0])
        n, both = len(i), lambda a: np.tile(a, 2)
        price = np.concatenate([q["bid"].to_numpy(float), q["ask"].to_numpy(float)])
        have = np.isfinite(price) & (price > 0)
        sigma = np.full(2 * n, np.nan)
        sigma[have] = vols.implied(price[have], both(K)[have], both(is_call)[have]) * np.sqrt(x.tree.T / T)
        for s, iv in (("bid", sigma[:n]), ("ask", sigma[n:])):
            with np.errstate(invalid="ignore"):
                greeks = Black76Pricer.greeks(x.forward, K, T, iv, x.discount, is_call)
            out.iloc[i, [out.columns.get_loc(c) for c in (f"{s}_iv", *(f"{s}_{g}" for g in GREEKS))]] = np.column_stack([iv, *(greeks[g] for g in GREEKS)])
    return out


def on_american(repo, rec: NameRecord, snapshot_ts: datetime, quotes: pd.DataFrame, mats: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The given quotes and maturities (all or part of the snapshot's) on the American forwards and vols."""
    snap = american_snap(repo, rec, snapshot_ts)
    mats = mats.copy()
    at = [snap.expiries.get(pd.Timestamp(e).date()) for e in mats["expiry_date"]]
    mats["forward"] = [x.forward if x else np.nan for x in at]
    mats["discount_factor"] = [x.discount if x else np.nan for x in at]
    if quotes.empty:
        return quotes, mats
    return snap.quotes[snap.quotes["instrument"].isin(set(quotes["instrument"]))].reset_index(drop=True), mats
