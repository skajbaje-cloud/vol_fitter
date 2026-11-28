"""Estimate the smile-dynamics coefficients from stored fits (one set per name group, plus a pooled one).

Changes: consecutive snapshots of a name, every expiry with an ok fit at both ends and T > T_MIN.
Driver u from the median dlnF across the name's expiries, so one bad forward does not move it.
Each equation is a Huber fit with standard errors clustered by snapshot time; terms are pruned one
at a time (largest p first) until every remaining one has p <= p_max. A pruned coefficient is 0.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

from vol_fitter.dynamics.model import ALL_GROUPS, DynamicsCoefs
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)

T_MIN = 0.02            # years; expiries closer than this are dropped (expiry-week noise)
X_MAX = 0.10            # |dlnF| above this is a bad forward, not a move
CLUSTER = "30min"       # snapshots of different names within this bucket share one market move
MIN_CHANGES = 300
MIN_CLUSTERS = 15

# equation -> (dependent column, {coefficient: regressor builder})
EQUATIONS = {
    "atm": ("da", {"lam_a": lambda d: d.s0 * d.u, "del_a": lambda d: d.u ** 2}),
    "skew": ("ds", {"lam_s": lambda d: (d.kp0 + d.kc0) * d.u}),
    "kappa_call": ("dkc", {"nu_c": lambda d: d.u}),
    "kappa_put": ("dkp", {"nu_p": lambda d: d.u}),
}


@dataclass(frozen=True)
class GroupEstimate:
    group_name: str
    coefs: DynamicsCoefs
    se: dict[str, float | None]          # None for a pruned coefficient
    p: dict[str, float | None]           # p-value of each term in the last fit it was part of
    n_changes: int
    n_names: int
    n_clusters: int
    window_start: pd.Timestamp
    window_end: pd.Timestamp


# ---------------------------------------------------------------- changes panel

def build_changes(fits: pd.DataFrame) -> pd.DataFrame:
    """fits: one row per (name, snapshot_ts, expiry_date) with group_name, T, forward, fit_status and the
    four params. Returns one row per expiry per consecutive snapshot pair, with pre-move params and changes."""
    cols = ["name", "group_name", "expiry_date", "t0", "t1", "x", "T", "a0", "s0", "kp0", "kc0",
            "da", "ds", "dkp", "dkc"]
    out = []
    for name, g in fits.groupby("name"):
        live = g[(g["forward"] > 0) & (g["T"] > T_MIN)]
        lnf = np.log(live.pivot_table(index="expiry_date", columns="snapshot_ts", values="forward"))
        ok = g[(g["fit_status"] == "ok") & (g["T"] > T_MIN)].set_index(["snapshot_ts", "expiry_date"]).sort_index()
        snaps = sorted(g["snapshot_ts"].unique())
        for t0, t1 in zip(snaps[:-1], snaps[1:]):
            if t0 not in lnf.columns or t1 not in lnf.columns:
                continue
            moves = (lnf[t1] - lnf[t0]).dropna()
            if len(moves) < 2 or abs(float(moves.median())) >= X_MAX:
                continue
            try:
                a, b = ok.loc[t0], ok.loc[t1]
            except KeyError:
                continue
            both = a.index.intersection(b.index)
            if not len(both):
                continue
            a, b = a.loc[both], b.loc[both]
            out.append(pd.DataFrame({
                "name": name, "group_name": g["group_name"].iloc[0] or ALL_GROUPS, "expiry_date": both,
                "t0": t0, "t1": t1, "x": float(moves.median()), "T": a["T"].to_numpy(),
                "a0": a["sigma_atm"].to_numpy(), "s0": a["skew"].to_numpy(),
                "kp0": a["kappa_put"].to_numpy(), "kc0": a["kappa_call"].to_numpy(),
                "da": (b["sigma_atm"] - a["sigma_atm"]).to_numpy(), "ds": (b["skew"] - a["skew"]).to_numpy(),
                "dkp": (b["kappa_put"] - a["kappa_put"]).to_numpy(), "dkc": (b["kappa_call"] - a["kappa_call"]).to_numpy(),
            }))
    if not out:
        return pd.DataFrame(columns=cols + ["u", "cluster"])
    d = pd.concat(out, ignore_index=True)
    d["u"] = -d["x"] / (d["a0"] * np.sqrt(d["T"]))
    d["cluster"] = pd.to_datetime(d["t1"]).dt.floor(CLUSTER).astype("int64")
    return d


# ---------------------------------------------------------------- regression

@dataclass(frozen=True)
class RobustFit:
    names: list[str]
    beta: np.ndarray
    se: np.ndarray

    def p(self, name: str) -> float:
        i = self.names.index(name)
        return float(2 * stats.norm.sf(abs(self.beta[i] / self.se[i]))) if self.se[i] > 0 else 0.0


def huber_fit(y: np.ndarray, X: np.ndarray, clusters: np.ndarray, names: list[str], c: float = 1.345,
              iters: int = 100) -> RobustFit:
    """Huber regression by IRLS (no intercept); sandwich covariance clustered by `clusters`."""
    y, X = np.asarray(y, float), np.asarray(X, float).reshape(len(y), -1)
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    w = np.ones_like(y)
    for _ in range(iters):
        r = y - X @ beta
        scale = 1.4826 * np.median(np.abs(r - np.median(r))) or 1e-12
        w = np.minimum(1.0, c * scale / np.maximum(np.abs(r), 1e-15))
        sw = np.sqrt(w)
        new = np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)[0]
        done = np.max(np.abs(new - beta)) < 1e-12 * (1 + np.max(np.abs(beta)))
        beta = new
        if done:
            break
    r = y - X @ beta
    bread = np.linalg.pinv(X.T @ (X * w[:, None]))
    score = X * (w * r)[:, None]
    groups = pd.Series(np.arange(len(y))).groupby(np.asarray(clusters)).indices
    meat = sum(np.outer(score[ix].sum(0), score[ix].sum(0)) for ix in groups.values())
    n, k, G = len(y), X.shape[1], len(groups)
    cov = bread @ meat @ bread * (G / max(G - 1, 1)) * ((n - 1) / max(n - k, 1))
    return RobustFit(list(names), beta, np.sqrt(np.clip(np.diag(cov), 0, None)))


def fit_pruned(d: pd.DataFrame, y: str, terms: dict, p_max: float) -> tuple[dict, dict, dict]:
    """Drop the term with the largest p until all have p <= p_max. Returns ({coef: value}, {coef: se}, {coef: p})."""
    keep = dict(terms)
    value, se, pval = {k: 0.0 for k in terms}, {k: None for k in terms}, {k: None for k in terms}
    while keep:
        f = huber_fit(d[y].to_numpy(), np.column_stack([b(d) for b in keep.values()]), d["cluster"].to_numpy(), list(keep))
        ps = {k: f.p(k) for k in keep}
        worst = max(ps, key=ps.get)
        if ps[worst] <= p_max:
            for i, k in enumerate(f.names):
                value[k], se[k], pval[k] = float(f.beta[i]), float(f.se[i]), ps[k]
            break
        pval[worst] = ps[worst]
        keep.pop(worst)
    return value, se, pval


def estimate_group(d: pd.DataFrame, group_name: str, p_max: float) -> GroupEstimate | None:
    if len(d) < MIN_CHANGES or d["cluster"].nunique() < MIN_CLUSTERS:
        logger.info("dynamics: %s skipped (%d changes, %d clusters)", group_name, len(d), d["cluster"].nunique())
        return None
    values, ses, ps = {}, {}, {}
    for y, terms in EQUATIONS.values():
        v, s, p = fit_pruned(d, y, terms, p_max)
        values.update(v), ses.update(s), ps.update(p)
    return GroupEstimate(
        group_name=group_name, coefs=DynamicsCoefs(**values), se=ses, p=ps, n_changes=len(d),
        n_names=d["name"].nunique(), n_clusters=d["cluster"].nunique(),
        window_start=pd.Timestamp(d["t0"].min()), window_end=pd.Timestamp(d["t1"].max()),
    )


def estimate_all(changes: pd.DataFrame, p_max: float = 0.01) -> list[GroupEstimate]:
    """One estimate per group with enough data, plus the pooled ALL_GROUPS fallback."""
    out = []
    for group, d in changes.groupby("group_name"):
        if group != ALL_GROUPS:
            est = estimate_group(d, str(group), p_max)
            if est:
                out.append(est)
    pooled = estimate_group(changes, ALL_GROUPS, p_max)
    if pooled:
        out.append(pooled)
    return out
