"""Sequential per-step calibration of (v0_k, beta_k) by trimmed Wasserstein-1, on fixed seeded draws.

Step 1 is the market: Z_1 = G_1^-1(U). For k >= 2, with steps 1..k-1 fixed,
  (v0_k, beta_k) = argmin W1(Y_{k-1} + Z_k, market Y_k)   over the sorted paths with u_i in [u_lo, 1 - u_lo].
Nelder-Mead in scaled coordinates (v0 / v0_start, beta sd(Z_{k-1}) / v0_start). A trial that breaks a guard
scores +inf; the accepted fit is re-run with the guards raising.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

from vol_fitter.coupling import chain, nig
from vol_fitter.coupling.marginals import model_smile_error
from vol_fitter.coupling.models import CouplingConfig, CouplingError, CouplingResult, MarketMarginal, NigShape, StepFit
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)


def _trimmed_index(n: int, u_lo: float) -> tuple[np.ndarray, np.ndarray]:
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


def _fit_step(k: int, y_prev, z_prev, eps, marg: MarketMarginal, prev: MarketMarginal, shape: NigShape,
              cfg: CouplingConfig) -> tuple[StepFit, np.ndarray]:
    idx, u = _trimmed_index(len(y_prev), cfg.u_lo)
    target = marg.quantile(u)
    zbar = float(np.mean(z_prev))

    def w1(v0, beta):
        z = chain.propagate(z_prev, eps, v0, beta, shape, zbar, step=k)
        return float(np.mean(np.abs(np.sort(y_prev + z)[idx] - target))), z

    v0_start = float(np.var(target) - np.var(np.sort(y_prev)[idx]))
    if v0_start <= 0.0:
        raise CouplingError(f"step {k} ({marg.expiry}): trimmed market variance of Y_k is not above the model's "
                            f"Y_{{k-1}} ({np.var(target):.6g} vs {np.var(target) - v0_start:.6g}): calendar inversion")
    tilt_unit = v0_start / float(np.std(z_prev))     # beta per unit of scaled tilt

    def objective(x):
        try:
            return w1(x[0] * v0_start, x[1] * tilt_unit)[0]
        except (chain.NegativeVarianceError, chain.MgfDomainError):
            return np.inf

    simplex = np.array([[1.0, 0.0], [1.15, 0.0], [1.0, -0.15]])
    res = minimize(objective, simplex[0], method="Nelder-Mead",
                   options={"initial_simplex": simplex, "xatol": cfg.nm_xatol, "fatol": cfg.nm_fatol,
                            "maxiter": cfg.nm_maxiter})
    v0, beta = float(res.x[0] * v0_start), float(res.x[1] * tilt_unit)
    dist, z = w1(v0, beta)                               # guards raise here: the accepted fit must satisfy both
    status = "ok" if res.success else f"nm: {res.message}"
    rmse, vmax = _smile_error(y_prev + z, marg, cfg)
    logger.info("step %d (%s): v0 = %.6g (start %.6g), beta = %.6g, cond ATM vol = %.4f, W1 = %.2e, "
                "vol RMS = %.3f pts, E[e^Z] - 1 = %.1e, %d evals", k, marg.expiry, v0, v0_start, beta,
                np.sqrt(v0 / (marg.T - prev.T)), dist, rmse, np.mean(np.exp(z)) - 1.0, res.nfev)
    fit = StepFit(k=k, expiry=marg.expiry, tau=marg.T - prev.T, v0=v0, beta=beta, z_mean_prev=zbar, w1=dist,
                  vol_rmse=rmse, vol_max=vmax, status=status, n_evals=int(res.nfev))
    return fit, z


def calibrate(marginals: list[MarketMarginal], cfg: CouplingConfig = CouplingConfig(),
              shape: NigShape | None = None) -> CouplingResult:
    """Fit the chain to the marginals (in expiry order). shape=None: NIG fit to expiry cfg.shape_step's marginal."""
    marginals = tuple(marginals)
    if any(b.T <= a.T for a, b in zip(marginals, marginals[1:])):
        raise CouplingError("marginals must be in strictly increasing T")
    shape_w1, shape_loc = float("nan"), (float("nan"), float("nan"))
    if shape is None:
        shape, mean, sd, shape_w1 = nig.fit_nig(marginals[cfg.shape_step - 1], cfg)
        shape_loc = (mean, sd)

    rng = np.random.default_rng(cfg.seed)
    n, N = len(marginals), cfg.n_paths
    u1 = rng.random(N)
    eps = [nig.sample(shape, rng, N) for _ in range(n - 1)]       # drawn once, never redrawn

    first = marginals[0]
    out_of_grid = (u1 < first.cdf[0]) | (u1 > first.cdf[-1])
    if out_of_grid.any():
        logger.debug("step 1: %d draws beyond the marginal's grid put at its ends", int(out_of_grid.sum()))
    Y = np.empty((N, n))
    Y[:, 0] = first.quantile(np.clip(u1, first.cdf[0], first.cdf[-1]))
    idx, u = _trimmed_index(N, cfg.u_lo)
    rmse, vmax = _smile_error(Y[:, 0], first, cfg)
    steps = [StepFit(k=1, expiry=first.expiry, tau=first.T, v0=float("nan"), beta=float("nan"), z_mean_prev=0.0,
                     w1=float(np.mean(np.abs(np.sort(Y[:, 0])[idx] - first.quantile(u)))),
                     vol_rmse=rmse, vol_max=vmax)]
    z_prev = Y[:, 0]
    for k in range(2, n + 1):
        fit, z = _fit_step(k, Y[:, k - 2], z_prev, eps[k - 2], marginals[k - 1], marginals[k - 2], shape, cfg)
        Y[:, k - 1] = Y[:, k - 2] + z
        steps.append(fit)
        z_prev = z
    return CouplingResult(config=cfg, marginals=marginals, shape=shape, shape_w1=shape_w1, shape_loc=shape_loc,
                          steps=tuple(steps), Y=Y)


def steps_table(result: CouplingResult):
    """Per-step summary as a DataFrame (the study's CSV)."""
    import pandas as pd
    rows = []
    for st, mg in zip(result.steps, result.marginals):
        rows.append({
            "step": st.k, "expiry": st.expiry, "T": mg.T, "tau": st.tau, "forward": mg.forward,
            "mkt_atm_vol": mg.smile[0] if mg.smile else np.nan,
            "v0": st.v0, "beta": st.beta, "cond_atm_vol": st.cond_atm_vol, "z_mean_prev": st.z_mean_prev,
            "w1": st.w1, "vol_rmse_pts": st.vol_rmse, "vol_max_pts": st.vol_max,
            "mkt_martingale_gap": mg.martingale_gap, "status": st.status, "n_evals": st.n_evals,
        })
    df = pd.DataFrame(rows)
    atm2T = df["mkt_atm_vol"] ** 2 * df["T"]
    df["mkt_fwd_atm_vol"] = np.sqrt(atm2T.diff().fillna(atm2T) / df["tau"])
    return df
