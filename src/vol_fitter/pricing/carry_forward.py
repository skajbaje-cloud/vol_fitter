"""Forwards from the carry snap: every expiry priced at one moment, against one spot.

The carry snap only has strikes near the money, which pin the forward but not the
discount factor (ForwardFitter takes DF from the wings). Rates don't move during a
snapshot, so each expiry's DF comes from its window fit, and the forward is the LAD
solution of  C - P = DF * (F - K)  with DF fixed: the spread-weighted median of
K + (C - P) / DF, which one strike pair already gives. An expiry the window didn't
fit (dropped by the cap) gets both F and DF from the carry quotes alone (needs two pairs).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from vol_fitter.pricing.forward_fitter import ForwardFitter

CARRY_COLUMNS = ["expiry_date", "T", "forward", "discount_factor", "df_source", "n_pairs", "forward_resid"]


def weighted_median(x: np.ndarray, w: np.ndarray) -> float:
    order = np.argsort(x)
    x, w = x[order], w[order]
    cum = np.cumsum(w)
    return float(x[np.searchsorted(cum, 0.5 * cum[-1])])


def fit_carry_forwards(carry: pd.DataFrame, discount_factors: dict) -> pd.DataFrame:
    """One row per carry-snap expiry with a usable forward (CARRY_COLUMNS)."""
    fitter = ForwardFitter()
    rows = []
    for expiry, group in carry.groupby("expiry_date"):
        pairs = fitter._merge_calls_puts(group)
        if pairs.empty:
            continue
        K, y, w = pairs["strike"].to_numpy(), pairs["mid_diff"].to_numpy(), pairs["weight"].to_numpy()
        T = float(group["T"].iloc[0])
        df = discount_factors.get(expiry)
        if df is not None and np.isfinite(df) and df > 0:
            implied = K + y / df
            forward, source = weighted_median(implied, w), "window"
            resid = float(np.sum(w * np.abs(implied - forward)) / np.sum(w))
        else:
            fit = fitter._fit_one(expiry, group)
            if fit is None:
                continue
            forward, df, source, resid = fit.forward, fit.discount_factor, "carry", fit.forward_fit_resid
        rows.append({"expiry_date": expiry, "T": T, "forward": float(forward), "discount_factor": float(df),
                     "df_source": source, "n_pairs": int(len(pairs)), "forward_resid": resid})
    return pd.DataFrame(rows, columns=CARRY_COLUMNS)
