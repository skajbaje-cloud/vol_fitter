"""Yesterday's marks of similar underlyings: the joint fit's starting point and its band.

Per T bucket and parameter (skew, kappa_put, kappa_call), over the group's names: each name
contributes one value (its median over its expiries in the bucket, from its latest fit before
the snapshot's day, well-fitted expiries only). From those: the median and the robust sd
(1.4826 * MAD). A bucket with fewer than min_names names in the group uses all groups; fewer
there too -> NaN (no start, no band). sigma_atm never has one: vol levels differ by name.

  start  every expiry starts at the median (sigma_atm from its own near-the-money quotes)
  band   the joint objective adds lam_G * max(|p - median| - n_sigma * sd, 0)^2 / scale^2:
         nothing inside the band, a quadratic pull back beyond it
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.smile import DeltaSmileModel

_COLS = ("skew", "kappa_put", "kappa_call")      # param vector slots 1..3
_MAD_TO_SD = 1.4826


class GroupReference:
    def __init__(self, marks: pd.DataFrame | None, group: str | None,
                 edges: tuple[float, ...] = config.GROUP_T_EDGES,
                 min_names: int = config.GROUP_MIN_NAMES,
                 min_inside: float = config.GROUP_MIN_INSIDE):
        self.edges = np.asarray(edges, dtype=float)
        n_buckets = len(self.edges) - 1
        self.median = np.full((n_buckets, 4), np.nan)      # bucket x (atm, skew, kappa_put, kappa_call)
        self.sd = np.full((n_buckets, 4), np.nan)
        self.n_names = np.zeros((n_buckets, 4), dtype=int)
        if marks is None or marks.empty:
            return
        m = marks[marks["pct_inside"].fillna(0).to_numpy(dtype=float) >= min_inside].copy()
        m["bucket"] = self._bucket(m["T"].to_numpy(dtype=float))
        m["in_group"] = (m["group_name"] == group) if group else False
        for j, col in enumerate(_COLS, start=1):
            per_name = (m[np.isfinite(m[col].to_numpy(dtype=float))]
                        .groupby(["bucket", "name_id"]).agg(v=(col, "median"), in_group=("in_group", "first"))
                        .reset_index())
            for b in range(n_buckets):
                here = per_name[per_name["bucket"] == b]
                for pool in (here[here["in_group"]], here):           # group first, then all groups
                    if len(pool) >= min_names:
                        v = pool["v"].to_numpy(dtype=float)
                        med = float(np.median(v))
                        self.median[b, j] = med
                        self.sd[b, j] = _MAD_TO_SD * float(np.median(np.abs(v - med)))
                        self.n_names[b, j] = len(pool)
                        break

    def _bucket(self, T: np.ndarray) -> np.ndarray:
        return np.clip(np.searchsorted(self.edges, T, side="right") - 1, 0, len(self.edges) - 2)

    def at(self, T) -> tuple[np.ndarray, np.ndarray]:
        """(median, sd) per maturity, each (len(T), 4); NaN where there's no reference (always sigma_atm)."""
        b = self._bucket(np.atleast_1d(np.asarray(T, dtype=float)))
        return self.median[b], self.sd[b]


def start_params(smile: DeltaSmileModel, frame: pd.DataFrame, expiries, T, ref: GroupReference) -> np.ndarray:
    """(E, 4) starting params: the expiry's own guess, overridden by the group median where there is one."""
    own = np.full((len(expiries), 4), np.nan)
    expiry_col = frame["expiry"].to_numpy()
    for e, expiry in enumerate(expiries):
        q = frame[expiry_col == expiry]
        has_quote = (np.isfinite(q["bid_iv"].to_numpy(dtype=float)) | np.isfinite(q["ask_iv"].to_numpy(dtype=float)))
        if has_quote.any():
            own[e] = smile.initial_guess(q)
    # An expiry with no quotes at all starts from the others (its params come from the term pull anyway).
    fill = np.nanmedian(own, axis=0) if np.isfinite(own).any() else np.array([0.2, 0.0, 0.0, 0.0])
    own = np.where(np.isfinite(own), own, fill)
    median, _ = ref.at(T)
    return np.where(np.isfinite(median), median, own)
