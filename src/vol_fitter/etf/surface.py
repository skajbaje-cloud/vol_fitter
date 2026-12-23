"""Implied vols of European options on the simulated fund price, and vol_fitter's smile fitted to them."""
from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares

from vol_fitter.coupling.models import CouplingError
from vol_fitter.pricing import jackel_iv
from vol_fitter.smile.delta_smile import smile_vol


def implied_vols(price_T: np.ndarray, T: float, sd_lo: float = -3.0, sd_hi: float = 2.5,
                 n: int = 56) -> tuple[float, np.ndarray, np.ndarray]:
    """(forward, k = ln K/F, vol): OTM calls and puts priced off the paths, inverted against the paths' own mean
    (undiscounted: the discount factor cancels in the inversion)."""
    bad = int(np.sum(~(price_T > 0)))
    if bad:
        raise CouplingError(f"{bad} of {len(price_T)} simulated fund prices are zero, negative or NaN")
    F = float(np.mean(price_T))
    x = price_T / F
    sd = float(np.std(np.log(x)))
    k = np.linspace(sd_lo, sd_hi, n) * sd
    K = np.exp(k)
    is_call = k >= 0.0
    prices = np.array([np.mean(np.maximum(x - kk, 0.0)) if cc else np.mean(np.maximum(kk - x, 0.0))
                       for kk, cc in zip(K, is_call)])
    s = jackel_iv.implied_total_stdev(prices, np.ones_like(K), K, is_call)
    return F, k, s / np.sqrt(T)


def fit_smile(k: np.ndarray, vol: np.ndarray, T: float, w: float, z_max: float = 2.5):
    """vol_fitter's (sigma_atm, skew, kappa_put, kappa_call) at sigmoid width w, least squares in vol over
    |z| <= z_max with z = Phi^-1(call delta) = (-k + vol^2 T / 2) / (vol sqrt T). Returns (params, rmse in vol pts)."""
    z = (-k + 0.5 * vol * vol * T) / (vol * np.sqrt(T))
    keep = np.isfinite(vol) & (np.abs(z) <= z_max)
    z, v = z[keep], vol[keep]
    atm0 = float(np.interp(0.0, z[::-1], v[::-1]))
    res = least_squares(lambda p: smile_vol(p, z, w) - v, x0=[atm0, 0.04, 0.03, 0.01],
                        bounds=([1e-4, -1.0, 0.0, 0.0], [5.0, 1.0, 1.0, 1.0]))
    err = smile_vol(res.x, z, w) - v
    return tuple(float(p) for p in res.x), float(100 * np.sqrt(np.mean(err * err)))
