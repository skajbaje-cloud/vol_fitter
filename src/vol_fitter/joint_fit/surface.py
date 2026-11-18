"""All expiries of one underlying fitted as one objective.

The surface is a model like any other for bidask_fit: its parameter vector is every
expiry's smile params stacked (E x 4, flattened), and each quote is priced with its
own expiry's row. So the objective is bidask_fit's, summed over all expiries,

  sum_e [ walls_e + floor_e + positivity_e ]  +  term pull  +  group band

with the last two appended through bidask_fit's model_penalty hook:

  term  sqrt(lam_T[k]) * (p[e+1,k] - p[e,k]) / (scale[k] * sqrt(max(ln(T[e+1]/T[e]), min_dlnt)))
        a random walk in ln T: no shape in T is assumed; extrapolates flat past the last quoted expiry
  band  sqrt(lam_G[k]) * max(|p[e,k] - median[e,k]| - n_sigma * sd[e,k], 0) / scale[k]
        zero within n_sigma robust sd of yesterday's group median (group_reference.py)

Outlier classification and the one refit are bidask_fit's, per expiry.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.bidask_fit import BidAskFitter, FitResult, FitStatus, QuoteClass
from vol_fitter.bidask_fit.residuals import ResidualFunction
from vol_fitter.logging_setup import get_logger
from vol_fitter.smile import DeltaSmileModel

logger = get_logger(__name__)

N_P = 4   # sigma_atm, skew, kappa_put, kappa_call


@dataclass(frozen=True)
class JointConfig:
    lam_term: tuple[float, ...] = config.JOINT_LAM_TERM
    scale: tuple[float, ...] = config.JOINT_SCALE
    min_dlnt: float = config.JOINT_MIN_DLNT
    lam_band: tuple[float, ...] = config.GROUP_BAND_LAMBDA
    n_sigma: float = config.GROUP_BAND_NSIGMA


class SurfaceModel:
    def __init__(self, smile: DeltaSmileModel, expiries, T, cfg: JointConfig = JointConfig(),
                 band_median: np.ndarray | None = None, band_sd: np.ndarray | None = None):
        """band_median / band_sd: (E, 4) group reference per expiry, NaN = no band for that param."""
        self.smile = smile
        self.expiries = pd.Index(expiries)
        self.E = len(self.expiries)
        scale = np.asarray(cfg.scale, float)
        lnT = np.log(np.maximum(np.asarray(T, dtype=float), 1e-6))
        dlnt = np.maximum(np.diff(lnT), cfg.min_dlnt)
        self.term_coef = np.sqrt(np.asarray(cfg.lam_term, float))[None, :] / (scale[None, :] * np.sqrt(dlnt)[:, None])
        nan = np.full((self.E, N_P), np.nan)
        med = nan if band_median is None else np.asarray(band_median, float).reshape(self.E, N_P)
        sd = nan if band_sd is None else np.asarray(band_sd, float).reshape(self.E, N_P)
        has = np.isfinite(med) & np.isfinite(sd)
        self.band_mid = np.where(has, med, 0.0)
        self.band_half = np.where(has, cfg.n_sigma * sd, 0.0)
        self.band_coef = np.where(has, (np.sqrt(np.asarray(cfg.lam_band, float)) / scale)[None, :], 0.0)

    def params(self, p) -> np.ndarray:
        return np.asarray(p, dtype=float).reshape(self.E, N_P)

    def __call__(self, p, quotes: pd.DataFrame) -> np.ndarray:
        code = self.expiries.get_indexer(quotes["expiry"])
        if (code < 0).any():
            raise ValueError("quote with an expiry the surface doesn't have")
        z = self.smile.z_of(quotes["delta"].to_numpy(dtype=float))
        return self.smile.vol_at_z(self.params(p)[code].T, z)

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        lb, ub = self.smile.bounds()
        return np.tile(lb, self.E), np.tile(ub, self.E)

    def term_pull(self, p) -> np.ndarray:
        return (self.term_coef * np.diff(self.params(p), axis=0)).ravel()

    def band(self, p) -> np.ndarray:
        excess = np.maximum(np.abs(self.params(p) - self.band_mid) - self.band_half, 0.0)
        return (self.band_coef * excess).ravel()

    def penalty(self, p) -> np.ndarray:
        """Positivity of every expiry's smile, then the term pull, then the group band."""
        P = self.params(p)
        return np.concatenate([self.smile.positivity_penalty(P[e]) for e in range(self.E)]
                              + [self.term_pull(p), self.band(p)])


@dataclass(frozen=True)
class ExpiryFit:
    expiry: object
    quotes: pd.DataFrame      # the expiry's rows of the frame, index reset
    result: FitResult         # the expiry's share of the joint fit


class JointFitter:
    def __init__(self, fitter: BidAskFitter, cfg: JointConfig = JointConfig()):
        self.fitter = fitter
        self.cfg = cfg

    def fit(self, smile: DeltaSmileModel, frame: pd.DataFrame, P0: np.ndarray,
            band_median: np.ndarray | None = None, band_sd: np.ndarray | None = None) -> list[ExpiryFit]:
        """frame: every expiry's quotes (needs expiry, T, delta, bid_iv, ask_iv); P0: (E, 4) start, expiries
        sorted by T; band_median / band_sd: (E, 4) group band in the same order (None = no band)."""
        expiries, T = expiries_by_T(frame)
        surf = SurfaceModel(smile, expiries, T, self.cfg, band_median, band_sd)
        lb, ub = surf.bounds()
        res = self.fitter.fit(surf, frame, np.clip(np.ravel(P0), lb, ub), (lb, ub), model_penalty=surf.penalty)
        return self._split(smile, surf, frame, res)

    def _split(self, smile, surf: SurfaceModel, frame: pd.DataFrame, res: FitResult) -> list[ExpiryFit]:
        """One FitResult per expiry, so storage and the UI see the same shape as an independent fit."""
        P = surf.params(res.p)
        P_first = None if res.p_first is None else surf.params(res.p_first)
        opt_failed = [f for f in res.flags if f.startswith("optimizer failed")]
        expiry_col = frame["expiry"].to_numpy()
        out = []
        for e, expiry in enumerate(surf.expiries):
            rows = expiry_col == expiry
            q = frame[rows].reset_index(drop=True)
            table = res.quotes[rows].reset_index(drop=True)
            used = ~table["excluded"].to_numpy(dtype=bool)
            cls = table["classification"]
            pct = float(table.loc[used, "inside"].mean()) if used.any() else 0.0

            flags = ["joint"] + opt_failed
            n_excl = int((used.size - used.sum()) - (cls == QuoteClass.DROPPED.value).sum())
            if n_excl:
                flags.append(f"refit without {n_excl} outlier(s)")
            for label, n in (("model_miss quote(s)", (cls == QuoteClass.MODEL_MISS.value).sum()),
                             ("quote(s) beyond x_max (no gradient)", table.loc[used, "x_capped"].sum())):
                if n:
                    flags.append(f"{int(n)} {label}")
            status = FitStatus.OK
            if opt_failed or not used.any():
                status = FitStatus.FAILED
            elif 1.0 - pct > self.fitter.cfg.max_outside_frac:
                status = FitStatus.FAILED
                flags.append(f"{1 - pct:.0%} of quotes outside (> {self.fitter.cfg.max_outside_frac:.0%})")

            p_first = None if P_first is None else P_first[e]
            out.append(ExpiryFit(expiry, q, FitResult(
                p=P[e], status=status, objective=self._objective(smile, q[used], P[e]), n_quotes=int(used.sum()),
                pct_inside=pct, pct_inside_by_expiry={expiry: pct}, quotes=table, flags=flags,
                p_first=p_first, refit_delta=None if p_first is None else P[e] - p_first, cfg=self.fitter.cfg,
            )))
        return out

    def _objective(self, smile, q: pd.DataFrame, p) -> float:
        """The expiry's own walls + floor (its share of the joint objective, without the term pull)."""
        if q.empty:
            return 0.0
        r = ResidualFunction(smile, q, self.fitter.spreads.build(q), self.fitter.penalty, self.fitter.cfg)(p)
        return float(np.sum(r ** 2))


def expiries_by_T(frame: pd.DataFrame) -> tuple[list, np.ndarray]:
    """The frame's expiries sorted by T, and their T."""
    t = frame.groupby("expiry", sort=False)["T"].first().sort_values(kind="stable")
    return list(t.index), t.to_numpy(dtype=float)
