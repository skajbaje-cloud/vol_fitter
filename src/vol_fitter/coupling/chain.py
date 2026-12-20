"""One step of the chain: Z_k = mu_k(h) + sigma_k(h) eps_k given the memory state h_k of the path.

  h_k = lambda h_{k-1} + Z_{k-1},  h_1 = 0      (lambda = 0: the previous period only; 1: the return since today)
  sigma_k^2(h) = v0 exp(c (h - E[h_k])) / E[exp(c (h_k - E[h_k]))]     (so v0 is the average conditional variance)
  mu_k(h) = -ln M_eps(sigma_k(h))                                      (E[e^Z_k | past] = 1)

Expectations are over the simulated paths. The variance is positive by construction; the one guard left raises,
never clips: sigma_k >= a - b, where the price ratio would have no mean.
"""
from __future__ import annotations

import numpy as np

from vol_fitter.coupling import nig
from vol_fitter.coupling.models import CouplingError, NigShape


class NegativeVarianceError(CouplingError):
    """v0 <= 0: not a variance (only an optimiser trial can ask for one)."""


class MgfDomainError(CouplingError):
    pass


def next_memory(h: np.ndarray, z: np.ndarray, lam: float) -> np.ndarray:
    """h_{k+1} = lambda h_k + Z_k."""
    return lam * h + z


def centring(h: np.ndarray, c: float) -> tuple[float, float]:
    """(E[h], E[exp(c (h - E[h]))]) over the paths: the law's centre and normaliser."""
    h_mean = float(np.mean(h))
    with np.errstate(over="ignore"):
        return h_mean, float(np.mean(np.exp(c * (h - h_mean))))


def sigma_k(h, v0: float, c: float, h_mean: float, h_norm: float, shape: NigShape, step: int | None = None) -> np.ndarray:
    if v0 <= 0.0:
        raise NegativeVarianceError(f"step {step}: v0 = {v0:.6g} <= 0")
    h = np.asarray(h, dtype=float)
    with np.errstate(over="ignore"):
        sig = np.sqrt(v0 * np.exp(c * (h - h_mean)) / h_norm)
    if not np.all(sig < shape.mgf_bound):
        worst = h[np.argmax(np.where(np.isfinite(sig), sig, np.inf))] if h.ndim else float(h)
        raise MgfDomainError(f"step {step}: sigma = {np.nanmax(sig):.4f} >= a - b = {shape.mgf_bound:.4f} at h = {worst:.4f}: "
                             f"E[e^Z] undefined (v0 = {v0:.6g}, c = {c:.6g})")
    return sig


def mu_k(sig: np.ndarray, shape: NigShape) -> np.ndarray:
    """Martingale drift: -ln M_eps(sigma), closed form."""
    return -np.log(nig.mgf(shape, sig))


def propagate(h: np.ndarray, eps: np.ndarray, v0: float, c: float, shape: NigShape,
              step: int | None = None) -> tuple[np.ndarray, float, float]:
    """Z_k for every path from its memory state h_k and fixed draw eps_k; also returns (E[h_k], normaliser)."""
    h_mean, h_norm = centring(h, c)
    sig = sigma_k(h, v0, c, h_mean, h_norm, shape, step)
    return mu_k(sig, shape) + sig * eps, h_mean, h_norm
