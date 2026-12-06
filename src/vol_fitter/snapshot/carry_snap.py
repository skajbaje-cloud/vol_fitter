"""Which contracts go in which request batch.

Carry snap: one batch, taken first, of call/put pairs at the strikes nearest spot across
every snapped expiry, so forwards (and the carry they imply) all come from one moment.
The strike count follows the number of expiries: CARRY_SNAP_OPTIONS // (2 * n_expiries),
at least 1; with more expiries than CARRY_SNAP_OPTIONS // 2, the latest are left out.

Window batches: the strike window split into batches of at most max_batch options,
whole expiries together where they fit. An expiry too big for one batch is split by
strike, nearest spot first, so the strikes the forward fit uses share the first batch.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from vol_fitter import config


def strikes_per_expiry(n_expiries: int, budget: int = config.CARRY_SNAP_OPTIONS) -> int:
    return max(1, budget // (2 * n_expiries)) if n_expiries else 0


def pick_carry(universe: pd.DataFrame, spot: float, budget: int = config.CARRY_SNAP_OPTIONS) -> pd.DataFrame:
    """Call/put pairs nearest spot for the first budget // 2 expiries, at most `budget` options in all."""
    expiries = sorted(universe["EXPIR_DATE"].unique())[: max(1, budget // 2)]
    n = strikes_per_expiry(len(expiries), budget)
    picked = []
    for expiry in expiries:
        g = universe[universe["EXPIR_DATE"] == expiry].drop_duplicates(subset=["STRIKE_PRC", "is_call"])
        sides = g.groupby("STRIKE_PRC")["is_call"].nunique()
        paired = sides[sides == 2].index.to_numpy(dtype=float)
        nearest = paired[np.argsort(np.abs(np.log(paired / spot)), kind="stable")[:n]]
        picked.append(g[g["STRIKE_PRC"].isin(nearest)])
    if not picked:
        return universe.iloc[0:0]
    return pd.concat(picked).sort_values(["EXPIR_DATE", "STRIKE_PRC", "is_call"])


def _split_expiry(group: pd.DataFrame, spot: float, max_batch: int) -> list[pd.DataFrame]:
    """Whole strikes (call and put together), nearest spot first, in chunks of at most max_batch options."""
    order = group.assign(_d=np.abs(np.log(group["STRIKE_PRC"] / spot))).sort_values(["_d", "STRIKE_PRC"])
    chunks, current, size = [], [], 0
    for _, strike_rows in order.groupby("STRIKE_PRC", sort=False):
        if size + len(strike_rows) > max_batch and current:
            chunks.append(pd.concat(current))
            current, size = [], 0
        current.append(strike_rows)
        size += len(strike_rows)
    if current:
        chunks.append(pd.concat(current))
    return [c.drop(columns="_d") for c in chunks]


def plan_batches(window: pd.DataFrame, spot: float, max_batch: int) -> list[pd.DataFrame]:
    """The window in request batches of at most max_batch options; expiries packed whole where they fit."""
    batches, current, size = [], [], 0
    for _, group in window.groupby("EXPIR_DATE", sort=True):
        for part in [group] if len(group) <= max_batch else _split_expiry(group, spot, max_batch):
            if size + len(part) > max_batch and current:
                batches.append(pd.concat(current))
                current, size = [], 0
            current.append(part)
            size += len(part)
    if current:
        batches.append(pd.concat(current))
    return batches
