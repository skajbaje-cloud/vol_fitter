"""One step of the chain: memory state, martingale per decile of h_k, the MGF guard, conditional call."""
from __future__ import annotations

import numpy as np
import pytest

from vol_fitter.coupling import StepFit, chain, nig
from vol_fitter.coupling.conditional import conditional_call

SHAPE = nig.shape_from_moments(-1.7, 8.0)


def _returns(n=1_000_000, seed=11):
    return 0.06 * nig.sample(SHAPE, np.random.default_rng(seed), n) - 0.002


def test_memory_state():
    z1, z2 = np.array([0.1, -0.2]), np.array([0.05, 0.0])
    h2 = chain.next_memory(np.zeros(2), z1, 0.6)
    assert h2 == pytest.approx(z1)                                    # h_2 = Z_1 whatever lambda
    assert chain.next_memory(h2, z2, 0.6) == pytest.approx(0.6 * z1 + z2)
    assert chain.next_memory(h2, z2, 0.0) == pytest.approx(z2)        # lambda = 0: previous period only
    assert chain.next_memory(h2, z2, 1.0) == pytest.approx(z1 + z2)   # lambda = 1: return since today


def test_martingale_in_every_decile_of_the_memory_state():
    h = chain.next_memory(_returns(seed=11), _returns(seed=21), 0.5)
    eps = nig.sample(SHAPE, np.random.default_rng(12), len(h))
    z, _, _ = chain.propagate(h, eps, 0.005, -4.0, SHAPE)
    edges = np.quantile(h, np.linspace(0, 1, 11))
    bucket = np.clip(np.searchsorted(edges, h, side="right") - 1, 0, 9)
    for d in range(10):
        e = np.exp(z[bucket == d])
        assert e.mean() == pytest.approx(1.0, abs=4 * e.std() / np.sqrt(len(e))), f"decile {d}"


def test_v0_is_the_average_conditional_variance():
    h = _returns(200_000)
    h_mean, h_norm = chain.centring(h, -4.0)
    sig = chain.sigma_k(h, 0.005, -4.0, h_mean, h_norm, SHAPE)
    assert np.mean(sig ** 2) == pytest.approx(0.005, rel=1e-12)
    assert np.all(sig > 0)                                            # positive by construction, no guard
    assert sig[np.argmin(h)] > sig[np.argmax(h)]                      # c < 0: vol up after a fall
    mu = chain.mu_k(sig, SHAPE)
    body = np.abs(h - h_mean) < 0.2                                   # -sigma^2/2 is only the small-sigma limit
    assert np.all(mu < 0) and np.allclose(mu[body], -0.5 * sig[body] ** 2, rtol=0.2)


def test_mgf_domain_breach_raises():
    with pytest.raises(chain.MgfDomainError, match="a - b"):
        chain.sigma_k(np.array([0.0]), SHAPE.mgf_bound ** 2 * 1.01, 0.0, 0.0, 1.0, SHAPE)
    # a steep c sends the far-left paths past the bound
    h = _returns(200_000)
    with pytest.raises(chain.MgfDomainError):
        chain.propagate(h, np.zeros_like(h), 0.005, -60.0, SHAPE, step=4)


def test_non_positive_v0_raises():
    with pytest.raises(chain.NegativeVarianceError):
        chain.sigma_k(np.array([0.0]), 0.0, -5.0, 0.0, 1.0, SHAPE)


def test_conditional_call_matches_monte_carlo():
    h_paths = _returns(200_000, seed=31)
    h_mean, h_norm = chain.centring(h_paths, -5.0)
    step = StepFit(k=2, expiry=None, tau=0.08, v0=0.005, c=-5.0, h_mean=h_mean, h_norm=h_norm,
                   w1=0.0, vol_rmse=0.0, vol_max=0.0)
    eps = nig.sample(SHAPE, np.random.default_rng(13), 2_000_000)
    for h in (-0.08, 0.0, 0.05):
        sig = chain.sigma_k(np.array([h]), step.v0, step.c, h_mean, h_norm, SHAPE)[0]
        z = chain.mu_k(np.array([sig]), SHAPE)[0] + sig * eps
        for k in (-0.05, 0.0, 0.04):
            payoff = np.maximum(np.exp(z) - np.exp(k), 0.0)
            assert conditional_call(step, SHAPE, h, k) == pytest.approx(
                payoff.mean(), abs=4 * payoff.std() / np.sqrt(len(eps)))
    # deep in the money the call is the forward: E[e^Z] - e^k
    assert conditional_call(step, SHAPE, 0.0, -3.0) == pytest.approx(1.0 - np.exp(-3.0), abs=1e-8)
