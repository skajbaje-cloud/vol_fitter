"""Market marginal of Y = ln(S_T / F) from a vol_fitter smile.

The smile lives in z = Phi^-1(call delta) = d1, so the strike is explicit:
  k(z) = ln(K/F) = 1/2 sigma(z)^2 T - z sigma(z) sqrt(T)
and the undiscounted Black-76 call per unit forward is N(z) - e^k N(z - sigma sqrt T).
P(Y <= k) = 1 + e^-k dC/dk (= e^-k dP/dk), by finite differences along the z grid on the OTM side.
"""
from __future__ import annotations

from datetime import date

import numpy as np
from scipy.stats import norm

from vol_fitter.coupling.models import CouplingConfig, CouplingError, MarketMarginal
from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing import jackel_iv
from vol_fitter.smile.delta_smile import smile_vol

logger = get_logger(__name__)

_CDF_TOL = 1e-9          # finite-difference noise allowed below 0 / above 1 / in a decrease


def strike_of_z(p, z: np.ndarray, w: float, T: float) -> tuple[np.ndarray, np.ndarray]:
    """(k(z), sigma(z)) for smile params p = (atm, skew, kappa_put, kappa_call)."""
    sig = smile_vol(p, z, w)
    return 0.5 * sig * sig * T - z * sig * np.sqrt(T), sig


def marginal_from_smile(p, T: float, forward: float, w: float, expiry: date | None = None,
                        cfg: CouplingConfig = CouplingConfig()) -> MarketMarginal:
    z = np.linspace(-cfg.z_max, cfg.z_max, cfg.z_points)
    k, sig = strike_of_z(p, z, w, T)
    if np.any(sig <= 0.0):
        raise CouplingError(f"{expiry}: smile vol <= 0 at z = {z[np.argmax(sig <= 0)]:.2f}")
    if np.any(np.diff(k) >= 0.0):
        bad = z[1:][np.diff(k) >= 0.0]
        raise CouplingError(f"{expiry}: k(z) not strictly decreasing (two deltas map to one strike) near z = {bad[0]:.2f}")

    d2 = z - sig * np.sqrt(T)
    call = norm.cdf(z) - np.exp(k) * norm.cdf(d2)
    put = np.exp(k) * norm.cdf(-d2) - norm.cdf(-z)
    z, k, call, put = z[::-1], k[::-1], call[::-1], put[::-1]     # k increasing from here on
    # 1 + e^-k dC/dk = e^-k dP/dk: differentiate the OTM side, the ITM side's e^k intrinsic swamps the FD error
    cdf = np.where(k < 0.0, np.exp(-k) * np.gradient(put, k, edge_order=2),
                   1.0 + np.exp(-k) * np.gradient(call, k, edge_order=2))
    if cdf.min() < -_CDF_TOL or cdf.max() > 1.0 + _CDF_TOL or np.any(np.diff(cdf) < -_CDF_TOL):
        i = int(np.argmin(np.diff(cdf))) if np.any(np.diff(cdf) < -_CDF_TOL) else int(np.argmin(cdf))
        raise CouplingError(f"{expiry}: butterfly arbitrage in the fit, CDF of ln(S/F) not monotone in [0, 1] "
                            f"near z = {z[i]:.2f} (k = {k[i]:.4f}, cdf range [{cdf.min():.2e}, {cdf.max():.6f}])")
    cdf = np.maximum.accumulate(np.clip(cdf, 0.0, 1.0))           # remove sub-tolerance noise only

    kmid = 0.5 * (k[1:] + k[:-1])
    gap = float(np.sum(np.exp(kmid) * np.diff(cdf)) + cdf[0] * np.exp(k[0]) + (1.0 - cdf[-1]) * np.exp(k[-1]) - 1.0)
    logger.debug("%s: T=%.4f, E[e^Y] - 1 = %.2e, CDF on grid [%.2e, %.8f]", expiry, T, gap, cdf[0], cdf[-1])
    return MarketMarginal(expiry=expiry, T=T, forward=forward, k=k, cdf=cdf, smile=tuple(float(x) for x in p),
                          smile_w=w, martingale_gap=gap)


def marginal_from_samples(y: np.ndarray, T: float, forward: float = 1.0, expiry: date | None = None,
                          n_points: int = 4001) -> MarketMarginal:
    """Empirical marginal (tests, synthetic 'markets'): the sample quantiles on an even probability grid."""
    u = (np.arange(n_points) + 0.5) / n_points
    k = np.quantile(np.asarray(y, dtype=float), u)
    return MarketMarginal(expiry=expiry, T=T, forward=forward, k=k, cdf=u,
                          martingale_gap=float(np.mean(np.exp(y)) - 1.0))


def model_smile_error(y: np.ndarray, marg: MarketMarginal, cfg: CouplingConfig,
                      z: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Smile of the simulated Y against the market's over |z| <= vol_z_max (or the z given): (z, market vol, model vol).

    Calls/puts (whichever is OTM) priced off the paths at the market's strikes k(z), inverted with Black-76
    against the paths' own forward mean(e^Y) (removes the MC error in E[e^Y] that would break put-call parity).
    """
    if marg.smile is None:
        raise CouplingError("model_smile_error needs a marginal built from a smile")
    if z is None:
        z = np.linspace(-cfg.vol_z_max, cfg.vol_z_max, cfg.vol_z_points)
    k, mkt = strike_of_z(marg.smile, z, marg.smile_w, marg.T)
    ey = np.exp(np.asarray(y, dtype=float))
    K = np.exp(k)
    is_call = k >= 0.0
    price = np.array([np.mean(np.maximum(ey - kk, 0.0)) if c else np.mean(np.maximum(kk - ey, 0.0))
                      for kk, c in zip(K, is_call)])
    s = jackel_iv.implied_total_stdev(price, np.full_like(K, ey.mean()), K, is_call)
    return z, mkt, s / np.sqrt(marg.T)
