"""Standardised NIG (mean 0, variance 1) set by its skew s and excess kurtosis kappa.

NIG(a, b, delta, m), gamma = sqrt(a^2 - b^2): mean m + delta b / gamma, variance delta a^2 / gamma^3,
skew 3 b / (a sqrt(delta gamma)), excess kurtosis 3 (1 + 4 b^2/a^2) / (delta gamma),
MGF exp(m u + delta (gamma - sqrt(a^2 - (b + u)^2))) for -a - b < u < a - b.
Admissible (s, kappa): kappa > 5 s^2 / 3 (the inverse-Gaussian limit |b| -> a), i.e. |s| < sqrt(3 kappa / 5).
The map (s, kappa) -> (a, b, delta, m) is also given per path (params, log_mgf) for a skew that moves with the state.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize
from scipy.stats import norminvgauss

from vol_fitter.coupling.models import CouplingConfig, CouplingError, MarketMarginal, NigShape
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)

_X_GRID = np.linspace(-25.0, 25.0, 10001)     # standardised axis for the numerical quantile (fitting)
_X_WIDE = np.linspace(-80.0, 80.0, 32001)     # the same step, out to the far tails (path draws: u down to 1e-7)


class InadmissibleShapeError(CouplingError):
    """(s, kappa) outside kappa > 5 s^2 / 3: no NIG has these moments."""


def skew_bound(kappa: float) -> float:
    """Largest |s| an NIG with excess kurtosis kappa can have: sqrt(3 kappa / 5)."""
    return float(np.sqrt(3.0 * kappa / 5.0))


def params(s, kappa: float):
    """(a, b, delta, m, gamma) of the standardised NIG, elementwise in s (kappa fixed); raises if any s is
    inadmissible."""
    s = np.asarray(s, dtype=float)
    if not np.all(kappa > 5.0 * s * s / 3.0):
        worst = float(s.flat[np.argmax(np.abs(s))]) if s.ndim else float(s)
        raise InadmissibleShapeError(f"NIG needs excess kurtosis > 5 s^2 / 3: s = {worst:.4f}, kappa = {kappa:.4f} "
                                     f"(|s| must stay below {skew_bound(kappa):.4f})")
    q = 3.0 / (kappa - 4.0 * s * s / 3.0)              # q = delta gamma
    rho = s * np.sqrt(q) / 3.0                         # rho = b / a
    a = np.sqrt(q) / (1.0 - rho * rho)
    b = rho * a
    gamma = a * np.sqrt(1.0 - rho * rho)
    delta = q / gamma
    return a, b, delta, -delta * b / gamma, gamma


def shape_from_moments(s: float, kappa: float) -> NigShape:
    a, b, delta, m, _ = params(s, kappa)
    return NigShape(s=float(s), kappa=float(kappa), a=float(a), b=float(b), delta=float(delta), m=float(m))


def log_mgf(s, kappa: float, u):
    """ln E[e^(u eps)] elementwise for eps ~ NIG(s, kappa) standardised (s, u broadcast); NaN where u >= a - b.

    Callers check the domain (u < a(s) - b(s)) themselves; this only evaluates.
    """
    a, b, delta, m, gamma = params(s, kappa)
    u = np.asarray(u, dtype=float)
    with np.errstate(invalid="ignore"):
        root = np.sqrt((a - b - u) * (a + b + u))      # sqrt(a^2 - (b + u)^2), better conditioned for a >> 1
    return m * u + delta * (gamma - root)


def moments(a: float, b: float, delta: float, m: float) -> tuple[float, float, float, float]:
    """(mean, variance, skew, excess kurtosis) of NIG(a, b, delta, m)."""
    g = np.sqrt(a * a - b * b)
    return (m + delta * b / g, delta * a * a / g ** 3, 3.0 * b / (a * np.sqrt(delta * g)),
            3.0 * (1.0 + 4.0 * b * b / (a * a)) / (delta * g))


def mgf(shape: NigShape, u) -> np.ndarray:
    """E[e^(u eps)]; raises outside the domain u < a - b (and u > -a - b)."""
    u = np.asarray(u, dtype=float)
    if np.any(u >= shape.a - shape.b) or np.any(u <= -shape.a - shape.b):
        raise CouplingError(f"NIG MGF undefined: u range [{u.min():.4f}, {u.max():.4f}] outside "
                            f"({-shape.a - shape.b:.4f}, {shape.a - shape.b:.4f})")
    root = np.sqrt(shape.a ** 2 - (shape.b + u) ** 2)
    return np.exp(shape.m * u + shape.delta * (shape.gamma - root))


def _scipy(shape: NigShape):
    return norminvgauss(shape.a * shape.delta, shape.b * shape.delta, loc=shape.m, scale=shape.delta)


def pdf(shape: NigShape, x) -> np.ndarray:
    return _scipy(shape).pdf(np.asarray(x, dtype=float))


def logpdf(shape: NigShape, x) -> np.ndarray:
    return _scipy(shape).logpdf(np.asarray(x, dtype=float))


def sample(shape: NigShape, rng: np.random.Generator, n: int) -> np.ndarray:
    """eps = m + b V + sqrt(V) G, V ~ IG(mean delta / gamma, shape delta^2), G ~ N(0, 1)."""
    v = rng.wald(shape.delta / shape.gamma, shape.delta ** 2, size=n)
    return shape.m + shape.b * v + np.sqrt(v) * rng.standard_normal(n)


def quantile(shape: NigShape, u, wide: bool = False) -> np.ndarray:
    """Quantile of eps by integrating the closed-form pdf on a fine grid (fast enough to sit in an optimiser).

    wide: integrate over [-80, 80] instead of [-25, 25], for draws that reach u ~ 1e-7 at any admissible skew.
    """
    x = _X_WIDE if wide else _X_GRID
    f = pdf(shape, x)
    cdf = np.concatenate([[0.0], np.cumsum(0.5 * (f[1:] + f[:-1]) * np.diff(x))])
    cdf /= cdf[-1]
    keep = np.concatenate([[True], np.diff(cdf) > 0.0])
    return np.interp(np.asarray(u, dtype=float), cdf[keep], x[keep])


def trimmed_u(n: int, u_lo: float) -> np.ndarray:
    """The plotting positions u_i = (i - 1/2) / n with u_lo <= u_i <= 1 - u_lo."""
    u = (np.arange(n) + 0.5) / n
    return u[(u >= u_lo) & (u <= 1.0 - u_lo)]


def fit_nig(marg: MarketMarginal, cfg: CouplingConfig = CouplingConfig(), n_u: int = 2000) -> tuple[NigShape, float, float, float]:
    """Fit Y ~ mean + sd * eps(s, kappa) to a market marginal by W1 on the trimmed quantile range.

    Returns (shape, mean, sd, W1). Only the shape (s, kappa) is carried into the coupling.
    """
    u = trimmed_u(n_u, cfg.u_lo)
    target = marg.quantile(u)

    def unpack(x):
        s = x[2]
        return x[0], np.exp(x[1]), s, 5.0 * s * s / 3.0 + np.exp(x[3])

    def objective(x):
        mean, sd, s, kappa = unpack(x)
        if kappa > 200.0 or abs(s) > 20.0:
            return np.inf
        return float(np.mean(np.abs(mean + sd * quantile(shape_from_moments(s, kappa), u) - target)))

    mid = float(marg.quantile(0.5))
    sd0 = float(marg.quantile(0.8413) - marg.quantile(0.1587)) / 2.0
    best = None
    for s0 in (-1.0, -0.3, 0.0):
        x0 = np.array([mid, np.log(sd0), s0, 0.0])
        res = minimize(objective, x0, method="Nelder-Mead",
                       options={"xatol": 1e-6, "fatol": 1e-10, "maxiter": 4000, "maxfev": 8000})
        if best is None or res.fun < best.fun:
            best = res
    mean, sd, s, kappa = unpack(best.x)
    shape = shape_from_moments(s, kappa)
    logger.info("NIG shape from %s: s = %.4f, kappa = %.4f, mean = %.5f, sd = %.5f, W1 = %.2e",
                marg.expiry, s, kappa, mean, sd, best.fun)
    return shape, float(mean), float(sd), float(best.fun)


def fit_width(marg: MarketMarginal, shape: NigShape, cfg: CouplingConfig = CouplingConfig(), n_u: int = 2000) -> float:
    """sd of Y ~ mean + sd * eps for a shape read elsewhere: fit_nig's fit with (s, kappa) held."""
    u = trimmed_u(n_u, cfg.u_lo)
    target, eps = marg.quantile(u), quantile(shape, u)
    res = minimize(lambda x: float(np.mean(np.abs(x[0] + np.exp(x[1]) * eps - target))), [float(np.median(target)), np.log(np.std(target))],
                   method="Nelder-Mead", options={"xatol": 1e-6, "fatol": 1e-10, "maxiter": 4000})
    return float(np.exp(res.x[1]))
