"""Estimate the smile-dynamics coefficients from stored fits and store them as the new current marks."""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.dynamics import DynamicsCoefs, GroupEstimate, build_changes, estimate_all
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)


def run_dynamics_estimate(repo: VolFitterRepository, since: datetime | None = None, until: datetime | None = None,
                          smile_w: float = config.SMILE_SIGMOID_W, p_max: float = 0.01,
                          write: bool = True) -> list[GroupEstimate]:
    """Only fits made with sigmoid width smile_w count (NULL = 0), so the kappas mean the same thing throughout."""
    panel = repo.fetch_fit_panel(since, until)
    w = panel["smile_w"].fillna(0.0).to_numpy(dtype=float)
    panel.loc[~np.isclose(w, smile_w), "fit_status"] = "other_w"
    estimates = estimate_all(build_changes(panel), p_max=p_max)
    if not estimates:
        logger.warning("dynamics: no group had enough changes with smile_w=%s", smile_w)
    elif write:
        repo.insert_dynamics(to_rows(estimates, smile_w, p_max, datetime.now().replace(microsecond=0)))
    return estimates


def to_rows(estimates: list[GroupEstimate], smile_w: float, p_max: float, created_ts: datetime) -> pd.DataFrame:
    rows = []
    for e in estimates:
        row = {"group_name": e.group_name, "created_ts": created_ts, "n_changes": e.n_changes, "n_names": e.n_names,
               "n_clusters": e.n_clusters, "window_start": e.window_start.to_pydatetime(),
               "window_end": e.window_end.to_pydatetime(), "smile_w": smile_w, "p_max": p_max}
        for k in DynamicsCoefs.NAMES:
            row[k] = getattr(e.coefs, k)
            row[f"{k}_se"] = e.se[k]
        rows.append(row)
    return pd.DataFrame(rows)
