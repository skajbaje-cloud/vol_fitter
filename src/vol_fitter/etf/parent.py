"""The parent's side of a coupled run: the monthly smiles of the fit it is coupled to, and its session calendar.

Only the smile parameters come from the fit, unchanged: spot, forwards and time to expiry are set from the close
(orchestration.coupled_inputs). An expiry the fitter marked failed because its quotes are tighter than the smile can
follow is used as long as the smile misses their mids by at most COUPLED_MAX_MISS between COUPLED_MISS_DELTAS; one that
didn't converge isn't.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.bidask_fit import FitConfig
from vol_fitter.db.fit_queries import UNSOLVED
from vol_fitter.pricing.business_time import calendar_code, trading_sessions
from vol_fitter.snapshot.expiry_filter import filter_expiries

PARAMS = ("sigma_atm", "skew", "kappa_put", "kappa_call")


@dataclass(frozen=True)
class ParentMonth:
    """One monthly expiry of the parent's fit."""
    expiry: date
    params: tuple[float, float, float, float]   # (sigma_atm, skew, kappa_put, kappa_call)
    w: float                         # sigmoid width
    status: str | None               # the fitter's own verdict: ok | failed; None: not fitted
    inside: float | None             # share of quotes inside bid-ask
    miss: float | None               # RMS distance from the quotes' mid vols, between COUPLED_MISS_DELTAS
    problem: str | None              # why it can't be used; None: it can


def _problem(status: str | None, flag: str | None, inside: float | None, miss: float | None) -> str | None:
    if status is None:
        return "isn't fitted"
    if status == "ok":
        return None
    # Fits from before the flag: with this many quotes inside, only the optimizer can have failed them.
    if flag == UNSOLVED or inside is None or inside >= 1 - FitConfig.max_outside_frac:
        return "didn't converge"
    if miss is None or miss > config.COUPLED_MAX_MISS:
        return f"misses its quotes by {100 * miss:.2f} vol points" if miss is not None else "has no two-sided quotes to check it on"
    return None


def smile_misses(quotes: pd.DataFrame) -> dict[date, float]:
    """{expiry: RMS(model - mid) in vol} over the quotes between COUPLED_MISS_DELTAS. quotes: repo.fetch_fit_spreads.

    u is that distance in half-spreads, floored at h_min by the fit. The spread is the snapped one: taking early exercise
    out moves both sides alike.
    """
    q = quotes[quotes["delta"].between(*config.COUPLED_MISS_DELTAS)]
    miss = q["u"] * np.maximum(0.5 * (q["ask_iv"] - q["bid_iv"]), FitConfig.h_min)
    mean = (miss ** 2).groupby(pd.to_datetime(q["expiry_date"]).dt.date).mean().dropna()
    return {e: float(np.sqrt(v)) for e, v in mean.items()}


def parent_months(fits: pd.DataFrame, quotes: pd.DataFrame, timezone: str | None, close: date) -> list[ParentMonth]:
    """The monthly expiries after the close, in order. fits: the parent's maturity_params at one snapshot; quotes: the
    same fit's repo.fetch_fit_spreads."""
    misses = smile_misses(quotes)
    rows = filter_expiries(fits, "monthly", timezone, col="expiry_date").sort_values("expiry_date")
    rows = rows.astype(object).where(rows.notna(), None)
    out = []
    for r in rows.itertuples():
        expiry = pd.Timestamp(r.expiry_date).date()
        if expiry > close:
            params = tuple(float("nan") if (v := getattr(r, p)) is None else float(v) for p in PARAMS)
            out.append(ParentMonth(expiry, params, float(r.smile_w or 0.0), r.fit_status, r.pct_inside, misses.get(expiry),
                                   _problem(r.fit_status, r.smile_quality_flag, r.pct_inside, misses.get(expiry))))
    return out


def usable_months(months: list[ParentMonth]) -> tuple[list[ParentMonth], str]:
    """The months that can be used, as far as each is and none is missing, and what comes after them."""
    out: list[ParentMonth] = []
    for m in months:
        if m.problem:
            return out, f"{m.expiry} {m.problem}"
        if out and (m.expiry.year * 12 + m.expiry.month) - (out[-1].expiry.year * 12 + out[-1].expiry.month) != 1:
            return out, f"no monthly is listed between {out[-1].expiry} and {m.expiry}"
        out.append(m)
    return out, "that's its last one"


def preceding_session(timezone: str | None):
    """d -> d if it's a session of the market of `timezone`, else the session before (Mon-Fri past the calendar)."""
    sessions = trading_sessions(calendar_code(timezone))
    last = sessions[-1].astype(object)

    def session(d: date) -> date:
        if d > last:
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            return d
        return sessions[int(np.searchsorted(sessions, np.datetime64(d, "D"), side="right")) - 1].astype(object)
    return session
