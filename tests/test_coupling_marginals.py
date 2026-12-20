"""Market marginal from a smile: a flat smile must give the lognormal law of ln(S/F)."""
from __future__ import annotations

import numpy as np
import pytest
from scipy.stats import norm

from vol_fitter.coupling import CouplingConfig, CouplingError, marginal_from_samples, marginal_from_smile
from vol_fitter.coupling.marginals import model_smile_error


@pytest.mark.parametrize("sigma,T", [(0.2, 0.08), (0.35, 1.0)])
def test_flat_smile_gives_normal(sigma, T):
    marg = marginal_from_smile([sigma, 0.0, 0.0, 0.0], T, 100.0, 0.7)
    sd = sigma * np.sqrt(T)
    exact = norm.cdf(marg.k, loc=-0.5 * sd * sd, scale=sd)
    assert np.max(np.abs(marg.cdf - exact)) < 1e-6
    u = np.linspace(0.005, 0.995, 99)
    assert marg.quantile(u) == pytest.approx(norm.ppf(u, loc=-0.5 * sd * sd, scale=sd), abs=1e-5)
    assert abs(marg.martingale_gap) < 1e-6


def test_skewed_smile_is_a_distribution():
    marg = marginal_from_smile([0.2, 0.045, 0.037, 0.01], 0.0717, 100.0, 0.7)
    assert np.all(np.diff(marg.cdf) >= 0.0) and 0.0 <= marg.cdf[0] < 1e-6 and marg.cdf[-1] > 1.0 - 1e-6
    assert abs(marg.martingale_gap) < 1e-5
    assert marg.quantile(0.5) > 0.0            # negative skew: the median sits above the mean of ln(S/F)


def test_two_deltas_on_one_strike_raises():
    # skew steeper than 1/sqrt(T) at the money folds k(z) over
    with pytest.raises(CouplingError, match="not strictly decreasing"):
        marginal_from_smile([0.3, 0.6, 0.0, 0.5], 4.0, 100.0, 0.0)


def test_butterfly_arbitrage_raises():
    # low ATM vol with a steep call-side skew: k(z) still monotone, but the density goes negative near the money
    with pytest.raises(CouplingError, match="butterfly"):
        marginal_from_smile([0.111, -0.225, 0.168, 0.159], 0.08, 100.0, 0.7, cfg=CouplingConfig(z_max=3.0))


def test_paths_reprice_their_own_smile():
    T, sigma = 0.25, 0.2
    marg = marginal_from_smile([sigma, 0.0, 0.0, 0.0], T, 1.0, 0.7)
    y = np.random.default_rng(1).normal(-0.5 * sigma * sigma * T, sigma * np.sqrt(T), 400_000)
    _, mkt, model = model_smile_error(y, marg, CouplingConfig())
    assert np.max(np.abs(model - mkt)) < 0.003


def test_sample_marginal_quantiles():
    y = np.random.default_rng(2).normal(0.0, 1.0, 200_000)
    marg = marginal_from_samples(y, 1.0)
    assert marg.quantile([0.1, 0.5, 0.9]) == pytest.approx(norm.ppf([0.1, 0.5, 0.9]), abs=0.02)
