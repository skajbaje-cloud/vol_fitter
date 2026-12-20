"""One step of the chain: memory state, clip, martingale per decile of h_k (fixed and state-dependent skew), both
guards, the per-path draw table, conditional call."""
from __future__ import annotations

import numpy as np
import pytest

from vol_fitter.coupling import CouplingError, StepFit, chain, nig
from vol_fitter.coupling.calibrate import reference_sd
from vol_fitter.coupling.conditional import conditional_call

SHAPE = nig.shape_from_moments(-1.7, 8.0)


def _returns(n=1_000_000, seed=11):
    return 0.06 * nig.sample(SHAPE, np.random.default_rng(seed), n) - 0.002


def _deciles(h):
    edges = np.quantile(h, np.linspace(0, 1, 11))
    return np.clip(np.searchsorted(edges, h, side="right") - 1, 0, 9)


def test_memory_state():
    z1, z2 = np.array([0.1, -0.2]), np.array([0.05, 0.0])
    h2 = chain.next_memory(np.zeros(2), z1, 0.6)
    assert h2 == pytest.approx(z1)                                    # h_2 = Z_1 whatever lambda
    assert chain.next_memory(h2, z2, 0.6) == pytest.approx(0.6 * z1 + z2)
    assert chain.next_memory(h2, z2, 0.0) == pytest.approx(z2)        # lambda = 0: previous period only
    assert chain.next_memory(h2, z2, 1.0) == pytest.approx(z1 + z2)   # lambda = 1: return since today


def test_state_clip():
    h = _returns(100_000)
    st = chain.State.of(h, half_width=0.2)                            # fixed: E[h] -/+ 0.2
    assert (st.lo, st.hi) == pytest.approx((h.mean() - 0.2, h.mean() + 0.2))
    assert st.clipped == pytest.approx((np.mean(h < st.lo), np.mean(h > st.hi)))
    assert st.clipped[0] > st.clipped[1]                              # negative skew: more clipped below
    assert np.all(st.x[(h >= st.lo) & (h <= st.hi)] == h[(h >= st.lo) & (h <= st.hi)])
    q = chain.State.of(h, clip_q=0.001)                               # the superseded quantile clip
    assert (q.lo, q.hi) == pytest.approx(tuple(np.quantile(h, [0.001, 0.999])))
    assert np.all(chain.State.of(h).x == h)
    with pytest.raises(CouplingError):
        chain.State.of(h, clip_q=0.001, half_width=0.2)


def test_reference_sd_of_the_memory_state():
    T = np.array([0.08, 0.16, 0.25])
    assert reference_sd(T, 0.2, 0.0) == pytest.approx([0.0, 0.2 * np.sqrt(0.08), 0.2 * np.sqrt(0.08)])
    assert reference_sd(T, 0.2, 1.0) == pytest.approx([0.0, 0.2 * np.sqrt(0.08), 0.2 * np.sqrt(0.16)])
    lam = 0.5
    assert reference_sd(T, 0.2, lam)[2] == pytest.approx(0.2 * np.sqrt(0.08 + lam ** 2 * 0.08))
    # the simulated state's sd matches it for independent normal returns at that vol
    rng = np.random.default_rng(4)
    z = [0.2 * np.sqrt(t) * rng.standard_normal(400_000) for t in np.diff(T, prepend=0.0)]
    h3 = chain.next_memory(chain.next_memory(np.zeros(400_000), z[0], lam), z[1], lam)
    assert np.std(h3) == pytest.approx(reference_sd(T, 0.2, lam)[2], rel=0.01)


@pytest.mark.parametrize("beta", [0.0, -2.0])
def test_martingale_in_every_decile_of_the_memory_state(beta):
    h = chain.next_memory(_returns(seed=11), _returns(seed=21), 0.5)
    state = chain.State.of(h, half_width=0.2)
    draws = chain.Draws(np.random.default_rng(12).random(len(h)), SHAPE)
    d = chain.propagate(state, draws, 0.005, -4.0, beta, SHAPE)
    if beta:
        assert np.ptp(d.s) > 0.5                                      # the skew really moves with the state
    bucket = _deciles(h)
    for k in range(10):
        e = np.exp(d.z[bucket == k])
        assert e.mean() == pytest.approx(1.0, abs=4 * e.std() / np.sqrt(len(e))), f"decile {k}"


def test_state_dependent_skew_is_the_conditional_skew():
    # paths in one narrow bucket of h: their eps follows the NIG with skew s0 + beta (x - hbar)
    h = _returns(1_000_000, seed=5)
    state = chain.State.of(h, half_width=0.2)
    draws = chain.Draws(np.random.default_rng(6).random(len(h)), SHAPE)
    d = chain.propagate(state, draws, 0.004, 0.0, -2.0, SHAPE)
    eps = (d.z - chain.mu_k(d.sig, d.s, SHAPE.kappa)) / d.sig
    q = np.array([0.02, 0.1, 0.25, 0.5, 0.75, 0.9, 0.98])
    for lo, hi in ((-0.2, -0.12), (0.06, 0.1)):
        inb = (h > lo) & (h < hi)
        s_bucket = float(np.mean(d.s[inb]))
        assert np.ptp(d.s[inb]) < 0.2
        exact = nig.quantile(nig.shape_from_moments(s_bucket, SHAPE.kappa), q)
        assert np.quantile(eps[inb], q) == pytest.approx(exact, abs=0.06), f"bucket {lo}..{hi}, s {s_bucket:.2f}"
    assert np.mean(d.s[h < -0.12]) > SHAPE.s + 0.2 > np.mean(d.s[h > 0.06]) + 0.3    # beta < 0: flatter after falls


def test_v0_is_the_average_conditional_variance():
    h = _returns(200_000)
    state = chain.State.of(h, half_width=0.24)
    h_norm = chain.normaliser(state.x, state.h_mean, -4.0)
    sig = chain.sigma_k(state.x, 0.005, -4.0, state.h_mean, h_norm)
    assert np.mean(sig ** 2) == pytest.approx(0.005, rel=1e-12)
    assert sig[np.argmin(h)] > sig[np.argmax(h)]                      # c < 0: vol up after a fall
    assert state.clipped[0] > 0 and sig[np.argmin(h)] == pytest.approx(sig[h < state.lo].max())  # flat beyond it
    mu = chain.mu_k(sig, SHAPE.s, SHAPE.kappa)
    body = np.abs(h - state.h_mean) < 0.2                             # -sigma^2/2 is only the small-sigma limit
    assert np.all(mu < 0) and np.allclose(mu[body], -0.5 * sig[body] ** 2, rtol=0.2)


def test_mgf_domain_breach_raises():
    with pytest.raises(chain.MgfDomainError, match="a - b"):
        chain.mu_k(np.array([SHAPE.mgf_bound * 1.001]), SHAPE.s, SHAPE.kappa)
    h = _returns(200_000)                                             # a steep c sends the far-left paths past it
    draws = chain.Draws(np.random.default_rng(1).random(len(h)), SHAPE)
    with pytest.raises(chain.MgfDomainError):
        chain.propagate(chain.State.of(h), draws, 0.005, -60.0, 0.0, SHAPE, step=4)
    # a positive skew has a much lower bound a(s) - b(s): the guard is per path
    assert nig.shape_from_moments(1.7, 8.0).mgf_bound < 0.7 < SHAPE.mgf_bound


def test_admissibility_guard_raises():
    bound = nig.skew_bound(SHAPE.kappa)
    with pytest.raises(chain.SkewAdmissibilityError, match="excess kurtosis"):
        chain.mu_k(np.array([0.05, 0.05]), np.array([-1.0, -bound * 1.001]), SHAPE.kappa)
    h = _returns(100_000)
    draws = chain.Draws(np.random.default_rng(2).random(len(h)), SHAPE)
    with pytest.raises(chain.SkewAdmissibilityError):                 # beta so steep the tails leave |s| < bound
        chain.propagate(chain.State.of(h, half_width=0.24), draws, 0.004, 0.0, 40.0, SHAPE)


def test_draw_table():
    u = np.random.default_rng(3).random(50_000)
    draws = chain.Draws(u, SHAPE)
    assert draws.eps(SHAPE.s) is draws.base
    assert np.any(np.isclose(draws.nodes, SHAPE.s, atol=1e-12))       # s0 is a node: beta = 0 is the fixed shape
    assert draws.eps(np.full(len(u), SHAPE.s)) == pytest.approx(draws.base, abs=1e-9)
    s = np.full(len(u), -1.0)                                         # between nodes: close to the exact quantile
    exact = nig.quantile(nig.shape_from_moments(-1.0, SHAPE.kappa), u, wide=True)
    assert np.max(np.abs(draws.eps(s) - exact)) < 5e-3
    with pytest.raises(chain.SkewAdmissibilityError):
        draws.eps(np.full(len(u), 0.9995 * nig.skew_bound(SHAPE.kappa)))


@pytest.mark.parametrize("beta", [0.0, -2.0])
def test_conditional_call_matches_monte_carlo(beta):
    state = chain.State.of(_returns(200_000, seed=31), half_width=0.24)
    h_norm = chain.normaliser(state.x, state.h_mean, -5.0)
    step = StepFit(k=2, expiry=None, tau=0.08, v0=0.005, c=-5.0, h_mean=state.h_mean, h_norm=h_norm,
                   w1=0.0, vol_rmse=0.0, vol_max=0.0, beta=beta, h_lo=state.lo, h_hi=state.hi)
    for h in (-0.08, 0.0, 0.05):
        x = float(np.clip(h, state.lo, state.hi))
        sig = float(chain.sigma_k(x, step.v0, step.c, step.h_mean, h_norm))
        s = float(chain.skew_k(x, SHAPE.s, beta, step.h_mean))
        eps = nig.sample(nig.shape_from_moments(s, SHAPE.kappa), np.random.default_rng(13), 2_000_000)
        z = float(chain.mu_k(sig, s, SHAPE.kappa)) + sig * eps
        for k in (-0.05, 0.0, 0.04):
            payoff = np.maximum(np.exp(z) - np.exp(k), 0.0)
            assert conditional_call(step, SHAPE, h, k) == pytest.approx(
                payoff.mean(), abs=4 * payoff.std() / np.sqrt(len(eps)))
    # deep in the money the call is the forward: E[e^Z] - e^k
    assert conditional_call(step, SHAPE, 0.0, -3.0) == pytest.approx(1.0 - np.exp(-3.0), abs=1e-8)
