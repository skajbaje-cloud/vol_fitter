"""Closed-form, vectorized Black-76 price and Greeks.

Standard formulas (not Jäckel-related — that machinery is only needed for
the inverse problem, implied vol; see jackel_iv.py). The discount factor DF
is converted to an equivalent continuously-compounded rate
r = -ln(DF)/T per expiry for the theta/rho formulas; d1/d2 themselves don't
depend on r since F is already the forward.

Pass vd (the fitted mid smile and the dynamics coefficients) to greeks() to add the vol-dynamics greeks:
  delta_vd = delta + vega * d sigma_K / dF          (sigma_K: the strike's vol as the smile follows the forward)
  gamma_vd = d delta_vd / dF
both by central bumps h = eps * F * sqrt(T) along the path in pricing/vol_dynamics.py.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import norm

from vol_fitter.pricing.vol_dynamics import VolDynamics, strike_vol


def _d1_d2(F: np.ndarray, K: np.ndarray, T: np.ndarray, sigma: np.ndarray):
    total_stdev = sigma * np.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * sigma * sigma * T) / total_stdev
    d2 = d1 - total_stdev
    return d1, d2


def forward_price(F: np.ndarray, K: np.ndarray, T: np.ndarray, sigma: np.ndarray, is_call: np.ndarray) -> np.ndarray:
    """Undiscounted price (i.e. price/DF)."""
    d1, d2 = _d1_d2(F, K, T, sigma)
    call = F * norm.cdf(d1) - K * norm.cdf(d2)
    put = K * norm.cdf(-d2) - F * norm.cdf(-d1)
    return np.where(is_call, call, put)


def price(F: np.ndarray, K: np.ndarray, T: np.ndarray, sigma: np.ndarray, DF: np.ndarray, is_call: np.ndarray) -> np.ndarray:
    return DF * forward_price(F, K, T, sigma, is_call)


def greeks(
    F: np.ndarray,
    K: np.ndarray,
    T: np.ndarray,
    sigma: np.ndarray,
    DF: np.ndarray,
    is_call: np.ndarray,
    vd: VolDynamics | None = None,
) -> dict[str, np.ndarray]:
    F, K, T, sigma, DF = (np.asarray(a, dtype=float) for a in (F, K, T, sigma, DF))
    is_call = np.asarray(is_call, dtype=bool)
    d1, d2 = _d1_d2(F, K, T, sigma)
    r = -np.log(DF) / T

    disc_price = price(F, K, T, sigma, DF, is_call)
    delta = np.where(is_call, DF * norm.cdf(d1), -DF * norm.cdf(-d1))
    gamma = DF * norm.pdf(d1) / (F * sigma * np.sqrt(T))
    vega = DF * F * norm.pdf(d1) * np.sqrt(T)
    theta = r * disc_price - DF * F * norm.pdf(d1) * sigma / (2.0 * np.sqrt(T))
    rho = -T * disc_price

    out = {"delta": delta, "gamma": gamma, "vega": vega, "theta": theta, "rho": rho}
    if vd is not None:
        out.update(_vd_greeks(F, K, T, DF, is_call, vd))
    return out


def _vd_greeks(F, K, T, DF, is_call, vd: VolDynamics) -> dict[str, np.ndarray]:
    h = vd.eps * F * np.sqrt(T)
    sig = {k: strike_vol(F + k * h, F, K, T, vd) for k in (-2, -1, 0, 1, 2)}

    def delta_vd(k: int) -> np.ndarray:
        Fk = F + k * h
        d1 = _d1_d2(Fk, K, T, sig[k])[0]
        delta = DF * (norm.cdf(d1) - np.where(is_call, 0.0, 1.0))
        vega = DF * Fk * norm.pdf(d1) * np.sqrt(T)
        return delta + vega * (sig[k + 1] - sig[k - 1]) / (2.0 * h)

    return {"delta_vd": delta_vd(0), "gamma_vd": (delta_vd(1) - delta_vd(-1)) / (2.0 * h)}
