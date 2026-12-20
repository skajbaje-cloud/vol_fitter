"""Plain data holders for the multi-expiry coupling (docs/plans/covered_call_coupling_plan.md). No fitting logic."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import numpy as np
from scipy.interpolate import PchipInterpolator


class CouplingError(ValueError):
    """The coupling cannot be built as specified (bad smile, inadmissible shape, guard breach): never patched over."""


@dataclass(frozen=True)
class CouplingConfig:
    n_paths: int = 200_000
    seed: int = 20261220
    u_lo: float = 0.005             # W1 uses the sorted paths with u in [u_lo, 1 - u_lo]
    z_max: float = 6.0              # market marginal: z = Phi^-1(call delta) grid over |z| <= z_max
    z_points: int = 4001
    expiry_filter: str = "monthly"
    shape_step: int = 1             # which expiry's marginal sets the NIG skew/kurtosis (1 = first)
    vol_z_max: float = 2.0          # model-vs-market smile error measured over |z| <= vol_z_max
    vol_z_points: int = 41
    nm_xatol: float = 1e-4          # Nelder-Mead tolerances, in the scaled (v0, beta) coordinates
    nm_fatol: float = 1e-8
    nm_maxiter: int = 400


@dataclass(frozen=True)
class MarketMarginal:
    """Law of Y = ln(S_T / F) for one expiry: CDF on an increasing log-moneyness grid, and its inverse."""
    expiry: date | None
    T: float
    forward: float
    k: np.ndarray                   # log-moneyness ln(K/F), strictly increasing
    cdf: np.ndarray                 # P(Y <= k), non-decreasing in [0, 1]
    smile: tuple[float, ...] | None = None   # (atm, skew, kappa_put, kappa_call) when built from a fit
    smile_w: float = 0.0
    martingale_gap: float = 0.0     # E[e^Y] - 1 on the grid
    _ppf: PchipInterpolator = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        keep = np.concatenate([[True], np.diff(self.cdf) > 0.0])   # PCHIP needs strictly increasing x
        object.__setattr__(self, "_ppf", PchipInterpolator(self.cdf[keep], self.k[keep], extrapolate=False))

    def quantile(self, u) -> np.ndarray:
        u = np.asarray(u, dtype=float)
        lo, hi = self.cdf[0], self.cdf[-1]
        if np.any((u < lo) | (u > hi)):
            raise CouplingError(f"quantile asked outside the grid's CDF range [{lo:.2e}, {hi:.6f}] ({self.expiry})")
        return self._ppf(u)

    def pdf(self) -> tuple[np.ndarray, np.ndarray]:
        """Density of Y at the grid midpoints."""
        mid = 0.5 * (self.k[1:] + self.k[:-1])
        return mid, np.diff(self.cdf) / np.diff(self.k)


@dataclass(frozen=True)
class NigShape:
    """Standardised NIG (mean 0, variance 1) with skew s and excess kurtosis kappa; (a, b, delta, m) as in the spec."""
    s: float
    kappa: float
    a: float
    b: float
    delta: float
    m: float

    @property
    def gamma(self) -> float:
        return float(np.sqrt(self.a * self.a - self.b * self.b))

    @property
    def mgf_bound(self) -> float:
        """M(u) is finite for u < a - b; a conditional scale sigma must stay below this."""
        return self.a - self.b


@dataclass(frozen=True)
class StepFit:
    """One step k: Z_k | Z_{k-1} = z  ~  mu_k(z) + sqrt(v0 + beta (z - z_mean_prev)) eps."""
    k: int
    expiry: date | None
    tau: float                      # T_k - T_{k-1}, in the fit's time measure
    v0: float                       # mean conditional variance (not annualised); NaN at step 1
    beta: float                     # variance tilt per unit of Z_{k-1}; NaN at step 1
    z_mean_prev: float              # E[Z_{k-1}] from the sample, the centring point
    w1: float                       # trimmed W1 of the model Y_k against the market
    vol_rmse: float                 # model-vs-market smile error over |z| <= vol_z_max, vol points
    vol_max: float
    status: str = "ok"
    n_evals: int = 0

    @property
    def cond_atm_vol(self) -> float:
        return float(np.sqrt(self.v0 / self.tau)) if self.v0 > 0 else float("nan")


@dataclass(frozen=True)
class CouplingResult:
    config: CouplingConfig
    marginals: tuple[MarketMarginal, ...]
    shape: NigShape
    shape_w1: float                 # W1 of the NIG fit to the shape expiry's marginal (NaN if the shape was given)
    shape_loc: tuple[float, float]  # (mean, sd) of that fit: only for plotting, not used by the chain
    steps: tuple[StepFit, ...]
    Y: np.ndarray                   # [N, n] cumulative log return against the forward, Y_k = ln(S_Tk / F_k)

    @property
    def Z(self) -> np.ndarray:
        """[N, n] per-period returns Z_k = Y_k - Y_{k-1}."""
        return np.diff(self.Y, axis=1, prepend=0.0)
