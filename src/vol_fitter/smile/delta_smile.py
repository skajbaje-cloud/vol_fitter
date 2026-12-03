"""Per-expiry smile in forward-delta space, on the normal-quantile axis z = Phi^-1(call delta).

  sigma(z) = atm + skew * z + kappa_call * z^2 + 2 (kappa_put - kappa_call) w^2 H(z / w)
  H(x)     = 1/2 [(x^2 + 1) Phi(x) + x phi(x)] - 1/4 - phi(0) x       (H(0) = H'(0) = 0, H'' = Phi)

so sigma(0) = atm, sigma'(0) = skew, and the convexity sigma''(z) = 2 kappa_call + 2 (kappa_put - kappa_call) Phi(z/w)
moves smoothly from 2 kappa_call (call wing, z << 0) to 2 kappa_put (put wing, z >> 0); at the money it is
kappa_put + kappa_call. The width w is one global constant (config.SMILE_SIGMOID_W), not fitted, and is stored
with every fit. w = 0 is the earlier kinked model: atm + skew z + kappa_put (z+)^2 + kappa_call (z-)^2.

z is a monotone relabelling of delta (it equals d1), so the model still lives in delta space;
it stretches the wings, where vol changes fastest per unit delta. Positive z is the put side.
Callable as model(p, quotes) for bidask_fit, reading only quotes["delta"].
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

from vol_fitter.logging_setup import get_logger
from vol_fitter.smile.models import SmileModelConfig

logger = get_logger(__name__)

_ATM_BAND = 0.25      # |z| band used to guess atm
_SKEW_BAND = 0.70     # |z| band used to guess skew
_PHI0 = 1.0 / np.sqrt(2.0 * np.pi)


def sigmoid_h(x) -> np.ndarray:
    """H(x) = 1/2 [(x^2 + 1) Phi(x) + x phi(x)] - 1/4 - phi(0) x: the twice-integrated normal CDF, H(0) = H'(0) = 0."""
    x = np.asarray(x, dtype=float)
    return 0.5 * ((x * x + 1.0) * norm.cdf(x) + x * norm.pdf(x)) - 0.25 - _PHI0 * x


def smile_vol(p, z, w: float) -> np.ndarray:
    """sigma(z) for params p = (atm, skew, kappa_put, kappa_call) and sigmoid width w (w = 0: kinked model)."""
    atm, skew, k_put, k_call = p
    z = np.asarray(z, dtype=float)
    if w <= 0.0:
        return atm + skew * z + k_put * np.maximum(z, 0.0) ** 2 + k_call * np.maximum(-z, 0.0) ** 2
    return atm + skew * z + k_call * z * z + 2.0 * (k_put - k_call) * w * w * sigmoid_h(z / w)


def smile_slope(p, z, w: float) -> np.ndarray:
    """d sigma / dz, using H'(x) = x Phi(x) + phi(x) - phi(0)."""
    _, skew, k_put, k_call = p
    z = np.asarray(z, dtype=float)
    if w <= 0.0:
        return skew + 2.0 * k_put * np.maximum(z, 0.0) - 2.0 * k_call * np.maximum(-z, 0.0)
    x = z / w
    return skew + 2.0 * k_call * z + 2.0 * (k_put - k_call) * w * (x * norm.cdf(x) + norm.pdf(x) - _PHI0)


class DeltaSmileModel:
    n_params = 4

    def __init__(self, cfg: SmileModelConfig = SmileModelConfig()):
        self.cfg = cfg
        self._grid_z = self.z_of(np.linspace(0.0, 1.0, cfg.grid_points))

    def z_of(self, delta) -> np.ndarray:
        c = self.cfg.delta_clip
        return norm.ppf(np.clip(np.asarray(delta, dtype=float), c, 1.0 - c))

    def vol_at_z(self, p, z: np.ndarray) -> np.ndarray:
        """p may hold scalars or arrays broadcastable against z (the joint fit passes one row per quote)."""
        return smile_vol(p, z, self.cfg.sigmoid_w)

    def vol_at_delta(self, p, delta) -> np.ndarray:
        return self.vol_at_z(p, self.z_of(delta))

    def __call__(self, p, quotes: pd.DataFrame) -> np.ndarray:
        return self.vol_at_delta(p, quotes["delta"].to_numpy(dtype=float))

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        return np.array(self.cfg.lower, dtype=float), np.array(self.cfg.upper, dtype=float)

    def positivity_penalty(self, p) -> np.ndarray:
        """Extra residuals for bidask_fit's model_penalty hook: zero while vol >= floor everywhere."""
        short = np.maximum(self.cfg.vol_floor - self.vol_at_z(p, self._grid_z), 0.0)
        return np.sqrt(self.cfg.floor_penalty_weight) * short

    def initial_guess(self, quotes: pd.DataFrame) -> np.ndarray:
        """atm from near-the-money mids, skew from a line through |z| < 0.7, no wings."""
        z = self.z_of(quotes["delta"].to_numpy(dtype=float))
        mid = 0.5 * (quotes["bid_iv"].to_numpy(dtype=float) + quotes["ask_iv"].to_numpy(dtype=float))
        ok = np.isfinite(mid) & np.isfinite(z)
        if not ok.any():
            mid = quotes["ask_iv"].to_numpy(dtype=float)
            ok = np.isfinite(mid) & np.isfinite(z)
        z, mid = z[ok], mid[ok]

        near = np.abs(z) < _ATM_BAND
        atm = float(np.median(mid[near])) if near.any() else float(mid[np.argmin(np.abs(z))])
        band = np.abs(z) < _SKEW_BAND
        skew = float(np.polyfit(z[band], mid[band], 1)[0]) if band.sum() >= 3 else 0.0

        lb, ub = self.bounds()
        return np.clip(np.array([atm, skew, 0.0, 0.0]), lb, ub)
