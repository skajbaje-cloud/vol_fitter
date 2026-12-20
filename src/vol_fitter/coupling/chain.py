"""One step of the chain: Z_k = mu_k(z) + sigma_k(z) eps_k given the previous period's return Z_{k-1} = z.

  sigma_k^2(z) = v0 + beta (z - z_mean_prev),   mu_k(z) = -ln M_eps(sigma_k(z))   (E[e^Z_k | past] = 1)

Guards raise, never clip: sigma_k^2 <= 0 anywhere, or sigma_k >= a - b (the price ratio would have no mean).
"""
from __future__ import annotations

import numpy as np

from vol_fitter.coupling import nig
from vol_fitter.coupling.models import CouplingError, NigShape


class NegativeVarianceError(CouplingError):
    pass


class MgfDomainError(CouplingError):
    pass


def sigma_k(z, v0: float, beta: float, z_mean_prev: float, shape: NigShape, step: int | None = None) -> np.ndarray:
    z = np.asarray(z, dtype=float)
    var = v0 + beta * (z - z_mean_prev)
    if np.any(var <= 0.0):
        bad = z[var <= 0.0]
        worst = bad[np.argmax(np.abs(bad - z_mean_prev))] if bad.ndim else float(bad)
        raise NegativeVarianceError(f"step {step}: conditional variance <= 0 at z = {worst:.5f} "
                                    f"(v0 = {v0:.6g}, beta = {beta:.6g}, z_mean_prev = {z_mean_prev:.6g})")
    sig = np.sqrt(var)
    if np.any(sig >= shape.mgf_bound):
        raise MgfDomainError(f"step {step}: sigma = {sig.max():.4f} >= a - b = {shape.mgf_bound:.4f}: "
                             f"E[e^Z] undefined (v0 = {v0:.6g}, beta = {beta:.6g})")
    return sig


def mu_k(sig: np.ndarray, shape: NigShape) -> np.ndarray:
    """Martingale drift: -ln M_eps(sigma), closed form."""
    return -np.log(nig.mgf(shape, sig))


def propagate(z_prev: np.ndarray, eps: np.ndarray, v0: float, beta: float, shape: NigShape,
              z_mean_prev: float | None = None, step: int | None = None) -> np.ndarray:
    """Z_k for every path, given that path's Z_{k-1} and its fixed draw eps_k. Centres on the sample mean by default."""
    zbar = float(np.mean(z_prev)) if z_mean_prev is None else z_mean_prev
    sig = sigma_k(z_prev, v0, beta, zbar, shape, step)
    return mu_k(sig, shape) + sig * eps
