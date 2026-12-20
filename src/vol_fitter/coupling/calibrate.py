"""Calibration of the chain on fixed seeded draws.

Inner (fixed memory decay lambda): step 1 is the market, Z_1 = G_1^-1(U); for k >= 2, with steps 1..k-1 fixed,
  (v0_k, c_k) = argmin W1(Y_{k-1} + Z_k, market Y_k)   over the sorted paths with u_i in [u_lo, 1 - u_lo],
by Nelder-Mead in scaled coordinates (v0 / v0_start, c sd(h_k)). A trial that breaks the MGF guard scores +inf.
The guard must not bind at the accepted fit: if the final simplex touches a broken trial, or the largest sigma_k over
the paths is within cfg.mgf_bind_margin of a - b, the step raises.
Outer: lambda minimises the sum over steps of W1, by a coarse scan then a bounded scalar search around its best.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize, minimize_scalar

from vol_fitter.coupling import chain, nig
from vol_fitter.coupling.marginals import model_smile_error
from vol_fitter.coupling.models import (CouplingConfig, CouplingError, CouplingResult, LambdaTrial, MarketMarginal,
                                        NigShape, StepFit)
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)


def trimmed_index(n: int, u_lo: float) -> tuple[np.ndarray, np.ndarray]:
    u = (np.arange(n) + 0.5) / n
    idx = np.nonzero((u >= u_lo) & (u <= 1.0 - u_lo))[0]
    return idx, u[idx]


def _smile_error(y: np.ndarray, marg: MarketMarginal, cfg: CouplingConfig) -> tuple[float, float]:
    if marg.smile is None:
        return float("nan"), float("nan")
    _, mkt, model = model_smile_error(y, marg, cfg)
    err = 100.0 * (model - mkt)
    if np.isnan(err).any():
        logger.warning("%s: %d strikes could not be inverted from the paths", marg.expiry, int(np.isnan(err).sum()))
    return float(np.sqrt(np.nanmean(err * err))), float(np.nanmax(np.abs(err)))


def _fit_step(k: int, y_prev, h, eps, marg: MarketMarginal, prev: MarketMarginal, shape: NigShape,
              cfg: CouplingConfig) -> tuple[StepFit, np.ndarray]:
    idx, u = trimmed_index(len(y_prev), cfg.u_lo)
    target = marg.quantile(u)

    def w1(v0, c):
        z, h_mean, h_norm = chain.propagate(h, eps, v0, c, shape, step=k)
        return float(np.mean(np.abs(np.sort(y_prev + z)[idx] - target))), z, h_mean, h_norm

    v0_start = float(np.var(target) - np.var(np.sort(y_prev)[idx]))
    if v0_start <= 0.0:
        raise CouplingError(f"step {k} ({marg.expiry}): trimmed market variance of Y_k is not above the model's "
                            f"Y_{{k-1}} ({np.var(target):.6g} vs {np.var(target) - v0_start:.6g}): calendar inversion")
    c_unit = 1.0 / float(np.std(h))                  # c per unit of scaled tilt: log-variance change per sd of h

    def objective(x):
        try:
            return w1(x[0] * v0_start, x[1] * c_unit)[0]
        except (chain.NegativeVarianceError, chain.MgfDomainError):
            return np.inf

    simplex = np.array([[1.0, 0.0], [1.15, 0.0], [1.0, -0.3]])
    res = minimize(objective, simplex[0], method="Nelder-Mead",
                   options={"initial_simplex": simplex, "xatol": cfg.nm_xatol, "fatol": cfg.nm_fatol,
                            "maxiter": cfg.nm_maxiter})
    v0, c = float(res.x[0] * v0_start), float(res.x[1] * c_unit)
    dist, z, h_mean, h_norm = w1(v0, c)               # the accepted fit must pass the guard
    ratio = float(chain.sigma_k(h, v0, c, h_mean, h_norm, shape, k).max() / shape.mgf_bound)
    margin = cfg.mgf_bind_margin if cfg.mgf_bind_margin is not None else CouplingConfig.mgf_bind_margin
    binds = not np.all(np.isfinite(res.final_simplex[1])) or ratio > 1.0 - margin   # labelled even when allowed
    if binds and cfg.mgf_bind_margin is not None:
        raise chain.MgfDomainError(f"step {k} ({marg.expiry}): the MGF guard binds at the fit: max sigma = "
                                   f"{ratio:.4f} (a - b) on the path with h = {h[np.argmax(c * h)]:.3f} "
                                   f"(v0 = {v0:.6g}, c = {c:.6g}); W1 wants a steeper law than E[e^Z] < inf allows there")
    rmse, vmax = _smile_error(y_prev + z, marg, cfg)
    logger.debug("step %d (%s): v0 = %.6g (start %.6g), c = %.4g, cond vol %.4f, W1 = %.2e, vol RMS = %.3f pts, "
                 "E[e^Z] - 1 = %.1e, %d evals", k, marg.expiry, v0, v0_start, c, np.sqrt(v0 / (marg.T - prev.T)),
                 dist, rmse, np.mean(np.exp(z)) - 1.0, res.nfev)
    fit = StepFit(k=k, expiry=marg.expiry, tau=marg.T - prev.T, v0=v0, c=c, h_mean=h_mean, h_norm=h_norm, w1=dist,
                  vol_rmse=rmse, vol_max=vmax, n_evals=int(res.nfev), mgf_ratio=ratio,
                  status=("mgf guard binds" if binds else "ok") if res.success else f"nm: {res.message}")
    return fit, z


def fit_chain(marginals: tuple[MarketMarginal, ...], shape: NigShape, u1: np.ndarray, eps: list[np.ndarray],
              lam: float, cfg: CouplingConfig) -> tuple[tuple[StepFit, ...], np.ndarray, np.ndarray]:
    """Inner calibration at a fixed lambda on the given draws: (steps, Y, H)."""
    n, N = len(marginals), len(u1)
    first = marginals[0]
    Y, H = np.empty((N, n)), np.zeros((N, n))
    Y[:, 0] = first.quantile(np.clip(u1, first.cdf[0], first.cdf[-1]))
    idx, u = trimmed_index(N, cfg.u_lo)
    rmse, vmax = _smile_error(Y[:, 0], first, cfg)
    steps = [StepFit(k=1, expiry=first.expiry, tau=first.T, v0=float("nan"), c=float("nan"), h_mean=0.0, h_norm=1.0,
                     w1=float(np.mean(np.abs(np.sort(Y[:, 0])[idx] - first.quantile(u)))), vol_rmse=rmse, vol_max=vmax)]
    z = Y[:, 0]
    for k in range(2, n + 1):
        H[:, k - 1] = chain.next_memory(H[:, k - 2], z, lam)
        fit, z = _fit_step(k, Y[:, k - 2], H[:, k - 1], eps[k - 2], marginals[k - 1], marginals[k - 2], shape, cfg)
        Y[:, k - 1] = Y[:, k - 2] + z
        steps.append(fit)
    return tuple(steps), Y, H


def calibrate(marginals: list[MarketMarginal], cfg: CouplingConfig = CouplingConfig(),
              shape: NigShape | None = None, lam: float | None = None) -> CouplingResult:
    """Fit the chain to the marginals (in expiry order).

    shape=None: NIG fit to expiry cfg.shape_step's marginal. lam=None: lambda fitted (scan, then bounded search);
    a number fixes it.
    """
    marginals = tuple(marginals)
    if any(b.T <= a.T for a, b in zip(marginals, marginals[1:])):
        raise CouplingError("marginals must be in strictly increasing T")
    shape_w1, shape_loc = float("nan"), (float("nan"), float("nan"))
    if shape is None:
        shape, mean, sd, shape_w1 = nig.fit_nig(marginals[cfg.shape_step - 1], cfg)
        shape_loc = (mean, sd)

    rng = np.random.default_rng(cfg.seed)
    u1 = rng.random(cfg.n_paths)
    eps = [nig.sample(shape, rng, cfg.n_paths) for _ in range(len(marginals) - 1)]   # drawn once, never redrawn

    trials: list[LambdaTrial] = []
    if lam is None:
        lam = _search_lambda(marginals, shape, u1, eps, cfg, trials)
    steps, Y, H = fit_chain(marginals, shape, u1, eps, lam, cfg)     # raises if the accepted fit breaks a guard
    for st in steps[1:]:
        logger.info("lambda %.3f, step %d (%s): v0 = %.6g, c = %.4g, cond vol %.4f, W1 = %.2e, vol RMS = %.3f pts",
                    lam, st.k, st.expiry, st.v0, st.c, st.cond_atm_vol, st.w1, st.vol_rmse)
    return CouplingResult(config=cfg, marginals=marginals, shape=shape, shape_w1=shape_w1, shape_loc=shape_loc,
                          steps=steps, lam=float(lam), Y=Y, H=H, trials=tuple(trials))


def _search_lambda(marginals, shape, u1, eps, cfg: CouplingConfig, trials: list[LambdaTrial]) -> float:
    if len(marginals) < 3:
        logger.info("fewer than 3 expiries: lambda does not enter (h_2 = Z_1); fixed at 0")
        return 0.0

    def run(lam: float, source: str) -> float:
        try:
            steps, _, _ = fit_chain(marginals, shape, u1, eps, lam, cfg)
        except CouplingError as exc:
            logger.warning("lambda %.3f: %s", lam, exc)
            trials.append(LambdaTrial(lam, np.inf, (), (), source, str(exc)))
            return np.inf
        w1 = tuple(st.w1 for st in steps[1:])
        trials.append(LambdaTrial(lam, float(sum(w1)), w1, tuple(st.vol_rmse for st in steps[1:]), source))
        logger.info("lambda %.3f (%s): sum W1 = %.5e, vol RMS %s", lam, source, sum(w1),
                    " ".join(f"{st.vol_rmse:.2f}" for st in steps[1:]))
        return float(sum(w1))

    scan = [(run(lam, "scan"), lam) for lam in cfg.lam_scan]
    best = min(scan)[1]
    step = min(np.diff(sorted(cfg.lam_scan))) if len(cfg.lam_scan) > 1 else 0.25
    lo, hi = max(0.0, best - step), min(1.0, best + step)
    minimize_scalar(lambda x: run(float(x), "search"), bounds=(lo, hi), method="bounded",
                    options={"xatol": cfg.lam_xatol})
    finite = [t for t in trials if np.isfinite(t.sum_w1)]
    if not finite:
        raise CouplingError(f"no lambda in [0, 1] gives a fit that passes the guards; last: {trials[-1].error}")
    return min(finite, key=lambda t: t.sum_w1).lam


def steps_table(result: CouplingResult):
    """Per-step summary as a DataFrame (the study's CSV), with the trimmed skew of Y_k: market vs model."""
    import pandas as pd
    from scipy.stats import skew

    idx, u = trimmed_index(result.Y.shape[0], result.config.u_lo)
    rows = []
    for j, (st, mg) in enumerate(zip(result.steps, result.marginals)):
        rows.append({
            "step": st.k, "expiry": st.expiry, "T": mg.T, "tau": st.tau, "forward": mg.forward,
            "mkt_atm_vol": mg.smile[0] if mg.smile else np.nan, "lam": result.lam,
            "v0": st.v0, "c": st.c, "cond_atm_vol": st.cond_atm_vol, "h_mean": st.h_mean, "h_norm": st.h_norm,
            "w1": st.w1, "vol_rmse_pts": st.vol_rmse, "vol_max_pts": st.vol_max, "mgf_ratio": st.mgf_ratio,
            "mkt_skew_trim": float(skew(mg.quantile(u))), "model_skew_trim": float(skew(np.sort(result.Y[:, j])[idx])),
            "mkt_martingale_gap": mg.martingale_gap, "status": st.status, "n_evals": st.n_evals,
        })
    df = pd.DataFrame(rows)
    atm2T = df["mkt_atm_vol"] ** 2 * df["T"]
    df["mkt_fwd_atm_vol"] = np.sqrt(atm2T.diff().fillna(atm2T) / df["tau"])
    return df


def trials_table(result: CouplingResult):
    """The outer search's record: lambda vs sum W1 and per-step vol RMS, sorted by lambda."""
    import pandas as pd

    rows = []
    for t in result.trials:
        row = {"lam": t.lam, "source": t.source, "sum_w1": t.sum_w1, "error": t.error}
        row.update({f"vol_rmse_step{k}": v for k, v in enumerate(t.vol_rmse, start=2)})
        rows.append(row)
    return pd.DataFrame(rows).sort_values("lam").reset_index(drop=True) if rows else pd.DataFrame()
