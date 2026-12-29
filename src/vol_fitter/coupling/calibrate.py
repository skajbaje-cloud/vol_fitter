"""Calibration of the chain on fixed seeded draws.

Step 1: Z_1 = G_1^-1(U) with U uniform on the market probabilities of |z| <= cfg.z1_cut (the first-expiry law
conditioned on that range), plus the shift that puts E[e^Z_1] back at 1.
Inner, for k >= 2 with steps 1..k-1 fixed and lambda fixed:
  (v0_k, c_k[, beta_k]) = argmin W1(Y_{k-1} + Z_k, market Y_k)   over the sorted paths with u_i in [u_lo, 1 - u_lo],
by Nelder-Mead in scaled coordinates (v0 / v0_start, c sd(h_k), beta sd(h_k)). A trial that breaks a guard scores
+inf. No guard may bind at the accepted fit: if the final simplex touches a broken trial, or the largest
sigma / (a(s) - b(s)) or |s| / sqrt(3 kappa / 5) over the paths is within cfg.mgf_bind_margin of 1, the step raises.
lambda: cfg.lam; when None, it minimises the sum over steps of W1 (coarse scan, then a bounded scalar search).
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
from scipy.optimize import minimize, minimize_scalar

from vol_fitter.coupling import chain, nig
from vol_fitter.coupling.marginals import model_smile_error, strike_of_z
from vol_fitter.coupling.models import (CouplingConfig, CouplingError, CouplingResult, LambdaTrial, MarketMarginal,
                                        NigShape, StepFit)
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)

_GUARDS = (chain.NegativeVarianceError, chain.MgfDomainError, chain.SkewAdmissibilityError)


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


def first_step(first: MarketMarginal, u1: np.ndarray, cfg: CouplingConfig) -> tuple[np.ndarray, float, float]:
    """(Z_1, shift, kept mass): the market law of Y_1 on |z| <= z1_cut, by the conditional quantile, shifted so the
    conditioned law has E[e^Y] = 1 (computed on a fine probability grid, not the paths)."""
    lo, hi = first.cdf[0], first.cdf[-1]
    if cfg.z1_cut is None or first.smile is None:
        if cfg.z1_cut is not None:
            logger.info("%s: marginal has no smile, so no z cut at step 1", first.expiry)
        return first.quantile(np.clip(u1, lo, hi)), 0.0, 1.0
    k_cut, _ = strike_of_z(first.smile, np.array([cfg.z1_cut, -cfg.z1_cut]), first.smile_w, first.T)
    u_a, u_b = np.interp(k_cut, first.k, first.cdf)            # z = +cut is the low strike
    if not lo < u_a < u_b < hi:
        raise CouplingError(f"{first.expiry}: |z| <= {cfg.z1_cut} is not inside the marginal's grid")
    grid = u_a + (u_b - u_a) * (np.arange(200_000) + 0.5) / 200_000
    shift = -float(np.log(np.mean(np.exp(first.quantile(grid)))))
    return first.quantile(u_a + (u_b - u_a) * u1) + shift, shift, float(u_b - u_a)


def _fit_step(k: int, y_prev, state: chain.State, draws: chain.Draws, marg: MarketMarginal, prev: MarketMarginal,
              shape: NigShape, cfg: CouplingConfig) -> tuple[StepFit, np.ndarray]:
    idx, u = trimmed_index(len(y_prev), cfg.u_lo)
    target = marg.quantile(u)

    def run(v0, c, beta):
        d = chain.propagate(state, draws, v0, c, beta, shape, step=k)
        return float(np.mean(np.abs(np.sort(y_prev + d.z)[idx] - target))), d

    v0_start = float(np.var(target) - np.var(np.sort(y_prev)[idx]))
    if v0_start <= 0.0:
        raise CouplingError(f"step {k} ({marg.expiry}): trimmed market variance of Y_k is not above the model's "
                            f"Y_{{k-1}} ({np.var(target):.6g} vs {np.var(target) - v0_start:.6g}): calendar inversion")
    unit = 1.0 / float(np.std(state.x))                 # c, beta per unit of scaled tilt: change per sd of h
    hits: dict[str, int] = {}

    def unpack(x):
        return x[0] * v0_start, x[1] * unit, (x[2] * unit if cfg.skew_tilt else 0.0)

    def objective(x):
        try:
            return run(*unpack(x))[0]
        except _GUARDS as exc:
            hits[type(exc).__name__] = hits.get(type(exc).__name__, 0) + 1
            return np.inf

    simplex = np.array([[1.0, 0.0], [1.15, 0.0], [1.0, -0.3]])
    if cfg.skew_tilt:
        simplex = np.array([[1.0, 0.0, 0.0], [1.15, 0.0, 0.0], [1.0, -0.3, 0.0], [1.0, 0.0, 0.3]])
    res = minimize(objective, simplex[0], method="Nelder-Mead",
                   options={"initial_simplex": simplex, "xatol": cfg.nm_xatol, "fatol": cfg.nm_fatol,
                            "maxiter": cfg.nm_maxiter * (2 if cfg.skew_tilt else 1)})
    v0, c, beta = (float(v) for v in unpack(res.x))
    dist, d = run(v0, c, beta)                           # the accepted fit must pass both guards
    s_path = np.broadcast_to(d.s, d.sig.shape)
    ratios = chain.mgf_ratio(d.sig, d.s, shape.kappa)
    i_mgf = int(np.argmax(ratios))
    i_skew = int(np.argmax(np.abs(s_path)))
    mgf_r = float(ratios[i_mgf])
    skew_r = float(abs(s_path[i_skew]) / nig.skew_bound(shape.kappa))
    margin = cfg.mgf_bind_margin if cfg.mgf_bind_margin is not None else CouplingConfig.mgf_bind_margin
    edge = not np.all(np.isfinite(res.final_simplex[1]))
    where = (f"step {k} ({marg.expiry}): v0 = {v0:.6g}, c = {c:.6g}, beta = {beta:.6g}; guard hits in the search "
             f"{hits or 'none'}")
    binds = []
    if mgf_r > 1.0 - margin or (edge and hits.get("MgfDomainError")):
        binds.append(f"MGF guard binds: max sigma / (a - b) = {mgf_r:.4f} on the path with h = {state.h[i_mgf]:.4f} "
                     f"(clipped {state.x[i_mgf]:.4f}, s = {s_path[i_mgf]:.3f})")
    if skew_r > 1.0 - margin or (edge and hits.get("InadmissibleShapeError")):
        binds.append(f"admissibility guard binds: max |s| / bound = {skew_r:.4f} (s = {s_path[i_skew]:.4f}) on the "
                     f"path with h = {state.h[i_skew]:.4f}")
    if edge and not binds:
        binds.append("a guard is active in the final simplex")
    if binds and cfg.mgf_bind_margin is not None:
        exc = chain.SkewAdmissibilityError if binds[0].startswith("admissibility") else chain.MgfDomainError
        raise exc(f"{where}: " + "; ".join(binds) + " at the fit")
    rmse, vmax = _smile_error(y_prev + d.z, marg, cfg)
    logger.debug("step %d (%s): v0 = %.6g (start %.6g), c = %.4g, beta = %.4g, cond vol %.4f, W1 = %.2e, "
                 "vol RMS = %.3f pts, E[e^Z] - 1 = %.1e, %d evals", k, marg.expiry, v0, v0_start, c, beta,
                 np.sqrt(v0 / (marg.T - prev.T)), dist, rmse, np.mean(np.exp(d.z)) - 1.0, res.nfev)
    status = ("; ".join(binds) if binds else "ok") if res.success else f"nm: {res.message}"
    fit = StepFit(k=k, expiry=marg.expiry, tau=marg.T - prev.T, v0=v0, c=c, h_mean=state.h_mean, h_norm=d.h_norm,
                  w1=dist, vol_rmse=rmse, vol_max=vmax, status=status, n_evals=int(res.nfev), mgf_ratio=mgf_r,
                  beta=beta, h_lo=state.lo, h_hi=state.hi, s_lo=float(s_path.min()), s_hi=float(s_path.max()),
                  skew_ratio=skew_r, clip_lo_frac=state.clipped[0], clip_hi_frac=state.clipped[1])
    return fit, d.z


def reference_sd(T, vol: float, lam: float) -> np.ndarray:
    """sd_ref(h_k), k = 1..n, for expiries T: the memory state's sd if past returns were independent at one vol,
    Var h_k = lambda^2 Var h_{k-1} + vol^2 tau_{k-1}, h_1 = 0."""
    tau = np.diff(np.asarray(T, dtype=float), prepend=0.0)
    var = np.zeros(len(tau))
    for k in range(1, len(tau)):
        var[k] = lam * lam * var[k - 1] + vol * vol * tau[k - 1]
    return np.sqrt(var)


def clip_vol(marginals, cfg: CouplingConfig) -> float:
    """The vol behind the fixed state clip: cfg.clip_vol, else the first expiry's ATM vol parameter."""
    if cfg.clip_vol is not None:
        return cfg.clip_vol
    if marginals[0].smile is None:
        raise CouplingError("the fixed state clip needs cfg.clip_vol when the first marginal has no smile")
    return float(marginals[0].smile[0])


def fit_chain(marginals: tuple[MarketMarginal, ...], shape: NigShape, u1: np.ndarray, us: list[np.ndarray],
              lam: float, cfg: CouplingConfig) -> tuple[tuple[StepFit, ...], np.ndarray, np.ndarray, float, float]:
    """Inner calibration at a fixed lambda on the given uniforms: (steps, Y, H, z1 shift, z1 mass)."""
    n, N = len(marginals), len(u1)
    first = marginals[0]
    sd_ref = (reference_sd([m.T for m in marginals], clip_vol(marginals, cfg), lam) if cfg.h_clip_sd is not None
              else np.full(n, np.nan))
    Y, H = np.empty((N, n)), np.zeros((N, n))
    Y[:, 0], shift, mass = first_step(first, u1, cfg)
    idx, u = trimmed_index(N, cfg.u_lo)
    rmse, vmax = _smile_error(Y[:, 0], first, cfg)
    steps = [StepFit(k=1, expiry=first.expiry, tau=first.T, v0=float("nan"), c=float("nan"), h_mean=0.0, h_norm=1.0,
                     w1=float(np.mean(np.abs(np.sort(Y[:, 0])[idx] - first.quantile(u)))), vol_rmse=rmse, vol_max=vmax,
                     s_lo=shape.s, s_hi=shape.s)]
    z = Y[:, 0]
    for k in range(2, n + 1):
        H[:, k - 1] = chain.next_memory(H[:, k - 2], z, lam)
        half = cfg.h_clip_sd * sd_ref[k - 1] if cfg.h_clip_sd is not None else None
        state = chain.State.of(H[:, k - 1], cfg.h_clip_q, half)
        draws = chain.Draws(us[k - 2], shape, cfg.skew_grid_points)   # the skew table is built only if used
        fit, z = _fit_step(k, Y[:, k - 2], state, draws, marginals[k - 1], marginals[k - 2], shape, cfg)
        fit = replace(fit, h_sd_ref=float(sd_ref[k - 1]))
        Y[:, k - 1] = Y[:, k - 2] + z
        steps.append(fit)
    return tuple(steps), Y, H, shift, mass


def calibrate(marginals: list[MarketMarginal], cfg: CouplingConfig = CouplingConfig(),
              shape: NigShape | None = None) -> CouplingResult:
    """Fit the chain to the marginals (in expiry order).

    shape=None: NIG fit to expiry cfg.shape_step's marginal. cfg.lam None: lambda fitted (scan, then bounded search).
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
    us = [rng.random(cfg.n_paths) for _ in range(len(marginals) - 1)]   # drawn once, never redrawn

    trials: list[LambdaTrial] = []
    lam = cfg.lam if cfg.lam is not None else _search_lambda(marginals, shape, u1, us, cfg, trials)
    steps, Y, H, shift, mass = fit_chain(marginals, shape, u1, us, lam, cfg)   # raises if a guard binds
    if cfg.z1_cut is not None:
        logger.info("step 1: |z| <= %.2f keeps %.6f of the market mass; shift %.3e restores E[e^Y_1] = 1",
                    cfg.z1_cut, mass, shift)
    for st in steps[1:]:
        logger.info("lambda %.3f, step %d (%s): v0 = %.6g, c = %.4g, beta = %.4g, cond vol %.4f, W1 = %.2e, "
                    "vol RMS = %.3f pts", lam, st.k, st.expiry, st.v0, st.c, st.beta, st.cond_atm_vol, st.w1,
                    st.vol_rmse)
    return CouplingResult(config=replace(cfg, lam=float(lam)), marginals=marginals, shape=shape, shape_w1=shape_w1,
                          shape_loc=shape_loc, steps=steps, lam=float(lam), Y=Y, H=H, trials=tuple(trials),
                          z1_shift=shift, z1_mass=mass)


def _search_lambda(marginals, shape, u1, us, cfg: CouplingConfig, trials: list[LambdaTrial]) -> float:
    if len(marginals) < 3:
        logger.info("fewer than 3 expiries: lambda does not enter (h_2 = Z_1); fixed at 0")
        return 0.0

    def run(lam: float, source: str) -> float:
        try:
            steps, *_ = fit_chain(marginals, shape, u1, us, lam, cfg)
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
            "skew_tilt": result.config.skew_tilt, "v0": st.v0, "c": st.c, "beta_skew": st.beta,
            "cond_atm_vol": st.cond_atm_vol, "h_mean": st.h_mean, "h_norm": st.h_norm, "h_lo": st.h_lo,
            "h_hi": st.h_hi, "h_sd_ref": st.h_sd_ref, "clip_lo_frac": st.clip_lo_frac,
            "clip_hi_frac": st.clip_hi_frac, "s_lo": st.s_lo, "s_hi": st.s_hi,
            "w1": st.w1, "vol_rmse_pts": st.vol_rmse, "vol_max_pts": st.vol_max, "mgf_ratio": st.mgf_ratio,
            "skew_ratio": st.skew_ratio,
            "mkt_skew_trim": float(skew(mg.quantile(u))), "model_skew_trim": float(skew(np.sort(result.Y[:, j])[idx])),
            "mkt_martingale_gap": mg.martingale_gap, "model_martingale_gap": float(np.mean(np.exp(result.Y[:, j])) - 1),
            "z1_shift": result.z1_shift if st.k == 1 else np.nan, "z1_mass": result.z1_mass if st.k == 1 else np.nan,
            "status": st.status, "n_evals": st.n_evals,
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
