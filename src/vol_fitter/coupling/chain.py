"""One step of the chain: Z_k = mu_k(h) + sigma_k(h) eps_k given the memory state h_k of the path.

  h_k = lambda h_{k-1} + Z_{k-1},  h_1 = 0      (lambda = 0: the previous period only; 1: the return since today)
  x = clip(h_k, h_lo, h_hi)                     (h_lo, h_hi = E h_k -/+ m sd_ref(h_k); the laws only)
  sigma_k^2(h) = v0 exp(c (x - hbar)) / E[exp(c (x - hbar))],   hbar = E[h_k]    (v0: average conditional variance)
  s_k(h) = s0 + beta (x - hbar)                 (beta = 0: the fixed first-expiry skew)
  eps_k = Q_{s_k(h)}(U_k), U_k uniform, Q_s the standardised NIG(s, kappa0) quantile
  mu_k(h) = -ln M_{eps; s_k(h)}(sigma_k(h))     (E[e^Z_k | past] = 1 path by path)

Expectations are over the simulated paths. Two guards raise, never clip: |s| < sqrt(3 kappa0 / 5) (an NIG with
that skew exists) and sigma < a(s) - b(s) (the price ratio has a mean).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vol_fitter.coupling import nig
from vol_fitter.coupling.models import CouplingError, NigShape


class NegativeVarianceError(CouplingError):
    """v0 <= 0: not a variance (only an optimiser trial can ask for one)."""


class MgfDomainError(CouplingError):
    pass


SkewAdmissibilityError = nig.InadmissibleShapeError


def next_memory(h: np.ndarray, z: np.ndarray, lam: float) -> np.ndarray:
    """h_{k+1} = lambda h_k + Z_k."""
    return lam * h + z


@dataclass(frozen=True)
class State:
    """The memory state of one step as the laws see it: x = clip(h, lo, hi), centred at E[h]."""
    h: np.ndarray
    x: np.ndarray
    h_mean: float
    lo: float
    hi: float

    @classmethod
    def of(cls, h, clip_q: float | None = None, half_width: float | None = None) -> "State":
        """No clip; or at E[h] -/+ half_width (fixed); or at the clip_q / 1 - clip_q quantiles of these h."""
        h = np.asarray(h, dtype=float)
        h_mean = float(np.mean(h))
        if half_width is not None and clip_q is not None:
            raise CouplingError("clip the state either at fixed levels or at quantiles, not both")
        if half_width is not None:
            lo, hi = h_mean - half_width, h_mean + half_width
        elif clip_q is not None:
            lo, hi = (float(v) for v in np.quantile(h, [clip_q, 1.0 - clip_q]))
        else:
            lo, hi = -np.inf, np.inf
        return cls(h=h, x=np.clip(h, lo, hi), h_mean=h_mean, lo=lo, hi=hi)

    @property
    def clipped(self) -> tuple[float, float]:
        """Share of paths clipped at (lo, hi)."""
        return float(np.mean(self.h < self.lo)), float(np.mean(self.h > self.hi))

    def at(self, h) -> np.ndarray:
        """x for other values of h (plots, the conditional call), with this step's clip."""
        return np.clip(np.asarray(h, dtype=float), self.lo, self.hi)


def normaliser(x: np.ndarray, h_mean: float, c: float) -> float:
    """E[exp(c (x - hbar))] over the paths."""
    with np.errstate(over="ignore"):
        return float(np.mean(np.exp(c * (x - h_mean))))


def sigma_k(x, v0: float, c: float, h_mean: float, h_norm: float, step: int | None = None) -> np.ndarray:
    """Conditional scale at clipped state(s) x. No domain check here: see check_mgf."""
    if v0 <= 0.0:
        raise NegativeVarianceError(f"step {step}: v0 = {v0:.6g} <= 0")
    with np.errstate(over="ignore"):
        return np.sqrt(v0 * np.exp(c * (np.asarray(x, dtype=float) - h_mean)) / h_norm)


def skew_k(x, s0: float, beta: float, h_mean: float) -> np.ndarray | float:
    """Conditional skew at clipped state(s) x; the scalar s0 when beta = 0 (one shape for every path)."""
    if beta == 0.0:
        return s0
    return s0 + beta * (np.asarray(x, dtype=float) - h_mean)


def mgf_ratio(sig, s, kappa: float) -> np.ndarray:
    """sigma / (a(s) - b(s)) per path: the MGF of eps at sigma is finite below 1. Raises if s is inadmissible."""
    a, b, *_ = nig.params(s, kappa)
    return np.asarray(sig, dtype=float) / (a - b)


def mu_k(sig, s, kappa: float, h=None, step: int | None = None) -> np.ndarray:
    """Martingale drift -ln M_{eps; s}(sigma), closed form, per path. Raises outside either guard."""
    ratio = mgf_ratio(sig, s, kappa)
    if not np.all(ratio < 1.0):
        i = int(np.argmax(np.where(np.isfinite(ratio), ratio, np.inf)))
        where = f" at h = {np.ravel(h)[i]:.4f}" if h is not None and np.ndim(h) else ""
        raise MgfDomainError(f"step {step}: sigma = {np.ravel(sig)[i]:.4f} >= a - b{where} "
                             f"(sigma / (a - b) = {np.ravel(ratio)[i]:.4f}): E[e^Z] undefined")
    return -nig.log_mgf(s, kappa, sig)


class Draws:
    """One step's fixed uniforms U_i mapped to standardised-NIG draws eps_i = Q_s(U_i).

    A single skew (beta = 0): the exact quantile at s0. A skew per path: linear interpolation in s between columns
    precomputed on skew_grid_points nodes that include s0 and span 0.999 of the admissible range |s| < sqrt(3 kappa / 5);
    a path whose skew leaves the nodes is inadmissible. The draws stay fixed while the parameters move, so the
    objective is deterministic and continuous in beta.
    """

    def __init__(self, u: np.ndarray, shape: NigShape, n_grid: int = 41):
        self.u = np.asarray(u, dtype=float)
        self.shape = shape
        self.n_grid = n_grid
        self.base = nig.quantile(shape, self.u, wide=True)
        self._nodes: np.ndarray | None = None
        self._table: np.ndarray | None = None

    def _build(self) -> None:
        s0, bound = self.shape.s, 0.999 * nig.skew_bound(self.shape.kappa)
        ds = 2.0 * bound / (self.n_grid - 1)
        below, above = int(np.floor((s0 + bound) / ds)), int(np.floor((bound - s0) / ds))
        self._nodes = s0 + ds * np.arange(-below, above + 1)
        self._table = np.empty((len(self.u), len(self._nodes)))
        for j, s in enumerate(self._nodes):
            self._table[:, j] = self.base if j == below else nig.quantile(
                nig.shape_from_moments(float(s), self.shape.kappa), self.u, wide=True)

    @property
    def nodes(self) -> np.ndarray:
        if self._nodes is None:
            self._build()
        return self._nodes

    def eps(self, s) -> np.ndarray:
        if np.ndim(s) == 0:
            if float(s) != self.shape.s:
                raise CouplingError("a single skew must be the base shape's s0")
            return self.base
        s = np.asarray(s, dtype=float)
        nodes = self.nodes
        if s.min() < nodes[0] or s.max() > nodes[-1]:
            raise SkewAdmissibilityError(f"conditional skew range [{s.min():.4f}, {s.max():.4f}] leaves "
                                         f"[{nodes[0]:.4f}, {nodes[-1]:.4f}] (|s| < {nig.skew_bound(self.shape.kappa):.4f})")
        pos = (s - nodes[0]) / (nodes[1] - nodes[0])
        j = np.clip(np.floor(pos).astype(np.int64), 0, len(nodes) - 2)
        w = pos - j
        rows = np.arange(len(s))
        return (1.0 - w) * self._table[rows, j] + w * self._table[rows, j + 1]


@dataclass(frozen=True)
class StepDraw:
    """One step's paths at given parameters: Z and what produced it."""
    z: np.ndarray
    sig: np.ndarray
    s: np.ndarray | float
    h_norm: float


def propagate(state: State, draws: Draws, v0: float, c: float, beta: float, shape: NigShape,
              step: int | None = None) -> StepDraw:
    """Z_k for every path from its state and fixed draw."""
    h_norm = normaliser(state.x, state.h_mean, c)
    sig = sigma_k(state.x, v0, c, state.h_mean, h_norm, step)
    s = skew_k(state.x, shape.s, beta, state.h_mean)
    mu = mu_k(sig, s, shape.kappa, state.h, step)          # raises on either guard before any draw is used
    return StepDraw(z=mu + sig * draws.eps(s), sig=sig, s=s, h_norm=h_norm)
