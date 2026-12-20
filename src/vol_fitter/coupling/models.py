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
    nm_xatol: float = 1e-4          # Nelder-Mead tolerances, in the scaled (v0, c) coordinates
    nm_fatol: float = 1e-8
    nm_maxiter: int = 400
    lam: float | None = 0.35        # memory decay lambda, fixed outside the fit; None: fitted by the outer search
    lam_scan: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0)   # outer search (lam None): coarse scan of lambda
    lam_xatol: float = 0.01         # bounded search for lambda around the best scan point
    mgf_bind_margin: float | None = 0.01   # accepted fit raises if max sigma > (1 - margin)(a(s) - b(s)) or
                                           # max |s| > (1 - margin) sqrt(3 kappa / 5): a guard binds.
                                           # None switches the check off (diagnostics only)
    z1_cut: float | None = 4.0      # step 1 drawn from the market law of Y_1 conditioned on |z| <= z1_cut
                                    # (z = Phi^-1(call delta)), shifted back to E[e^Y_1] = 1. None: no cut
    h_clip_sd: float | None = 4.0   # variance (and skew) law sees h_k clipped at E h_k -/+ h_clip_sd sd_ref(h_k), with
                                    # sd_ref^2 = clip_vol^2 sum_j lambda^(2(k-1-j)) tau_j (independent past returns at
                                    # one vol). None: no fixed clip
    clip_vol: float | None = None   # that vol; None: the first expiry's ATM vol parameter
    h_clip_q: float | None = None   # alternative: clip at the q / 1 - q quantiles of the simulated h_k (drifts out
                                    # with the chain's own tail; superseded). None: off
    skew_tilt: bool = False         # conditional skew s_k(h) = s0 + beta_k (clip(h) - E h_k), beta_k fitted per step
    skew_grid_points: int = 41      # skew nodes of the per-path quantile table (only with skew_tilt)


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
    """One step k, with x = clip(h, h_lo, h_hi):
    Z_k | h_k = h  ~  mu_k(h) + sqrt(v0 exp(c (x - h_mean)) / h_norm) eps,  eps ~ NIG(s0 + beta (x - h_mean), kappa0)."""
    k: int
    expiry: date | None
    tau: float                      # T_k - T_{k-1}, in the fit's time measure
    v0: float                       # mean conditional variance (not annualised); NaN at step 1
    c: float                        # log-variance per unit of the memory state h_k; NaN at step 1
    h_mean: float                   # E[h_k] over the paths, the centring point
    h_norm: float                   # E[exp(c (h_k - h_mean))] over the paths
    w1: float                       # trimmed W1 of the model Y_k against the market
    vol_rmse: float                 # model-vs-market smile error over |z| <= vol_z_max, vol points
    vol_max: float
    status: str = "ok"
    n_evals: int = 0
    mgf_ratio: float = float("nan") # max over paths of sigma_k / (a(s) - b(s)) at the accepted fit (1 = on the bound)
    beta: float = 0.0               # skew per unit of the memory state (0 without the skew tilt)
    h_lo: float = -np.inf           # clip of the state in the variance and skew laws
    h_hi: float = np.inf
    s_lo: float = float("nan")      # range of the conditional skew s_k(h) over the paths
    s_hi: float = float("nan")
    skew_ratio: float = float("nan")  # max |s_k(h)| / sqrt(3 kappa / 5) (1 = on the NIG admissibility bound)
    h_sd_ref: float = float("nan")  # the reference sd of h_k the fixed clip is a multiple of
    clip_lo_frac: float = 0.0       # share of paths clipped at h_lo / at h_hi
    clip_hi_frac: float = 0.0

    @property
    def cond_atm_vol(self) -> float:
        """Annualised root of the average conditional variance v0."""
        return float(np.sqrt(self.v0 / self.tau)) if self.v0 > 0 else float("nan")


@dataclass(frozen=True)
class LambdaTrial:
    """One inner calibration at a fixed memory decay lambda (the outer search's record)."""
    lam: float
    sum_w1: float                   # outer objective; inf if a step could not be fitted
    w1: tuple[float, ...]           # per step k >= 2
    vol_rmse: tuple[float, ...]
    source: str                     # "scan" | "search"
    error: str = ""


@dataclass(frozen=True)
class CouplingResult:
    config: CouplingConfig
    marginals: tuple[MarketMarginal, ...]
    shape: NigShape
    shape_w1: float                 # W1 of the NIG fit to the shape expiry's marginal (NaN if the shape was given)
    shape_loc: tuple[float, float]  # (mean, sd) of that fit: only for plotting, not used by the chain
    steps: tuple[StepFit, ...]
    lam: float                      # memory decay: h_k = lam h_{k-1} + Z_{k-1}
    Y: np.ndarray                   # [N, n] cumulative log return against the forward, Y_k = ln(S_Tk / F_k)
    H: np.ndarray                   # [N, n] memory state h_k each step was conditioned on (h_1 = 0)
    trials: tuple[LambdaTrial, ...] = ()
    z1_shift: float = 0.0           # added to the cut step-1 law so E[e^Y_1] = 1 (0 without a cut)
    z1_mass: float = 1.0            # market probability of |z| <= z1_cut, the mass step 1 keeps

    @property
    def Z(self) -> np.ndarray:
        """[N, n] per-period returns Z_k = Y_k - Y_{k-1}."""
        return np.diff(self.Y, axis=1, prepend=0.0)
