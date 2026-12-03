"""One strike's implied vol along the smile-dynamics path, for the DeltaVD / GammaVD greeks.

At forward F the smile is the current fit moved by dynamics.model.predict with u = -ln(F/F0) / (atm sqrt T),
and the strike is read off it at its own z = d1(F, K, sigma_K), solved by Newton.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vol_fitter.dynamics.model import DynamicsCoefs, predict
from vol_fitter.smile.delta_smile import smile_slope, smile_vol

_NEWTON_STEPS = 30


@dataclass(frozen=True)
class VolDynamics:
    """The fitted mid smile at the current forward, and the group's dynamics coefficients.

    params: (atm, skew, kappa_put, kappa_call), scalars or arrays broadcastable against K.
    eps: forward bump h = eps * F * sqrt(T).
    """
    params: tuple
    coefs: DynamicsCoefs
    w: float
    eps: float = 0.01


def strike_vol(F, F0, K, T, vd: VolDynamics) -> np.ndarray:
    """sigma_K(F): the vol of strike K once the forward has moved from F0 to F and the smile has followed."""
    F, F0, K, T = (np.asarray(a, dtype=float) for a in (F, F0, K, T))
    atm = np.asarray(vd.params[0], dtype=float)
    p = predict(vd.params, -np.log(F / F0) / (atm * np.sqrt(T)), vd.coefs)
    lnfk, rt = np.log(F / K), np.sqrt(T)
    z = lnfk / (atm * rt) + 0.5 * atm * rt              # d1 at the atm vol: the starting point
    for _ in range(_NEWTON_STEPS):                      # solve g(z) = z - d1(sigma(z)) = 0
        sig = smile_vol(p, z, vd.w)
        d1 = lnfk / (sig * rt) + 0.5 * sig * rt
        dg = 1.0 + (d1 - sig * rt) / sig * smile_slope(p, z, vd.w)   # 1 + (d2 / sigma) sigma_z
        z = z - (z - d1) / np.maximum(dg, 0.1)
    return smile_vol(p, z, vd.w)
