"""One step of the chain: martingale per conditioning decile, guards, conditional call."""
from __future__ import annotations

import numpy as np
import pytest

from vol_fitter.coupling import StepFit, chain, nig
from vol_fitter.coupling.conditional import conditional_call

SHAPE = nig.shape_from_moments(-1.7, 8.0)


def _z_prev(n=1_000_000, seed=11):
    return 0.06 * nig.sample(SHAPE, np.random.default_rng(seed), n) - 0.002


def test_martingale_in_every_decile_of_the_previous_return():
    z_prev = _z_prev()
    eps = nig.sample(SHAPE, np.random.default_rng(12), len(z_prev))
    v0 = 0.005
    beta = -0.8 * v0 / (z_prev.max() - z_prev.mean())
    z = chain.propagate(z_prev, eps, v0, beta, SHAPE)
    edges = np.quantile(z_prev, np.linspace(0, 1, 11))
    bucket = np.clip(np.searchsorted(edges, z_prev, side="right") - 1, 0, 9)
    for d in range(10):
        e = np.exp(z[bucket == d])
        assert e.mean() == pytest.approx(1.0, abs=4 * e.std() / np.sqrt(len(e))), f"decile {d}"


def test_conditional_variance_moves_with_beta():
    z = np.array([-0.1, 0.0, 0.05])
    sig = chain.sigma_k(z, 0.005, -0.02, 0.0, SHAPE)
    assert sig ** 2 == pytest.approx([0.007, 0.005, 0.004])
    mu = chain.mu_k(sig, SHAPE)
    assert np.all(mu < 0) and mu == pytest.approx(-0.5 * sig ** 2, rel=0.2)


def test_negative_variance_raises():
    z_prev = _z_prev(10_000)
    eps = np.zeros_like(z_prev)
    v0 = 0.005
    beta = -1.5 * v0 / (z_prev.max() - z_prev.mean())
    with pytest.raises(chain.NegativeVarianceError, match="variance <= 0"):
        chain.propagate(z_prev, eps, v0, beta, SHAPE, step=3)


def test_mgf_domain_breach_raises():
    big = SHAPE.mgf_bound ** 2 * 1.01
    with pytest.raises(chain.MgfDomainError, match="a - b"):
        chain.sigma_k(np.array([0.0]), big, 0.0, 0.0, SHAPE)


def test_conditional_call_matches_monte_carlo():
    step = StepFit(k=2, expiry=None, tau=0.08, v0=0.005, beta=-0.02, z_mean_prev=0.0, w1=0.0, vol_rmse=0.0, vol_max=0.0)
    eps = nig.sample(SHAPE, np.random.default_rng(13), 2_000_000)
    for z_prev in (-0.08, 0.0, 0.05):
        z = chain.propagate(np.full_like(eps, z_prev), eps, step.v0, step.beta, SHAPE, z_mean_prev=0.0)
        for k in (-0.05, 0.0, 0.04):
            payoff = np.maximum(np.exp(z) - np.exp(k), 0.0)
            assert conditional_call(step, SHAPE, z_prev, k) == pytest.approx(
                payoff.mean(), abs=4 * payoff.std() / np.sqrt(len(eps)))
    # at k = -inf-ish the call is the forward: E[e^Z] - e^k
    assert conditional_call(step, SHAPE, 0.0, -3.0) == pytest.approx(1.0 - np.exp(-3.0), abs=1e-8)
