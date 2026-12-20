"""Calibration against 'market' marginals the model itself produced.

What the marginals identify: with lambda known, (v0_k, c_k) come back closely. beta_k (the state-dependent skew)
only weakly: its sign comes back, but across seeds and up to 400k paths it scatters by about +-0.6 around the truth
(the trimmed W1 is flat along beta, which trades off against c_k). lambda itself is only weakly identified by the trimmed W1 of the marginals (a true 0.6 is
fitted near 0.2, a true 1.0 near 0.6; the true parameters do not minimise the objective on finite samples), so only
its search mechanics and the lambda = 0 end are tested.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from scipy.stats import norm

from vol_fitter.coupling import (CouplingConfig, calibrate, chain, marginal_from_samples, marginal_from_smile, nig,
                                 trials_table)
from vol_fitter.coupling.calibrate import first_step, reference_sd
from vol_fitter.coupling.marginals import strike_of_z

SHAPE = nig.shape_from_moments(-1.2, 4.0)
TAUS = (0.08, 0.09, 0.08, 0.085)
V0 = (0.004, 0.0045, 0.004)
C = (-4.0, -3.0, -3.5)
BETA = (-1.5, -1.0, -1.2)
VOL1 = 0.06 / np.sqrt(TAUS[0])                       # step 1's vol: the fixed state clip's reference


def _cfg(**kw):
    return CouplingConfig(clip_vol=VOL1, **kw)


def _truth(lam: float, beta=(0.0, 0.0, 0.0), n=600_000, seed=99, shape=SHAPE):
    rng = np.random.default_rng(seed)
    z = 0.06 * nig.sample(shape, rng, n)
    z += -np.log(np.mean(np.exp(z)))                 # step 1 a martingale
    sd_ref = reference_sd(np.cumsum(TAUS), VOL1, lam)
    ys, h = [z.copy()], np.zeros(n)
    for k, (v0, c, b) in enumerate(zip(V0, C, beta), start=2):
        h = chain.next_memory(h, z, lam)
        draws = chain.Draws(rng.random(n), shape)
        state = chain.State.of(h, half_width=CouplingConfig.h_clip_sd * sd_ref[k - 1])
        z = chain.propagate(state, draws, v0, c, b, shape).z
        ys.append(ys[-1] + z)
    return [marginal_from_samples(y, t) for y, t in zip(ys, np.cumsum(TAUS))]


def test_recovers_v0_and_c_at_known_lambda():
    res = calibrate(_truth(0.6), _cfg(n_paths=200_000, seed=5, lam=0.6), shape=SHAPE)
    assert res.lam == 0.6 and not res.trials
    for st, v0, c in zip(res.steps[1:], V0, C):
        assert st.status == "ok" and st.beta == 0.0
        assert st.h_lo == pytest.approx(st.h_mean - 4 * st.h_sd_ref) and 0 < st.clip_lo_frac < 0.05
        assert st.v0 == pytest.approx(v0, rel=0.05), f"step {st.k}"
        assert st.c == pytest.approx(c, rel=0.2), f"step {st.k}"
        assert st.w1 < 5e-4
    assert res.H[:, 1] == pytest.approx(res.Z[:, 0])                              # h_2 = Z_1
    assert res.H[:, 2] == pytest.approx(0.6 * res.H[:, 1] + res.Z[:, 1])


def test_recovers_v0_c_and_beta_skew_at_known_lambda():
    shape = nig.shape_from_moments(-1.2, 6.0)                      # room for the skew to move: |s| < 1.90
    cfg = _cfg(n_paths=200_000, seed=5, lam=0.6, skew_tilt=True)
    res = calibrate(_truth(0.6, BETA, shape=shape), cfg, shape=shape)
    for st, v0, c, b in zip(res.steps[1:], V0, C, BETA):
        assert st.status == "ok"
        assert st.v0 == pytest.approx(v0, rel=0.05), f"step {st.k}"
        assert st.c == pytest.approx(c, rel=0.25), f"step {st.k}"
        assert st.beta < 0 and st.beta == pytest.approx(b, abs=1.0), f"step {st.k}"   # weakly identified
        assert st.skew_ratio < 1.0 and st.s_lo < shape.s < st.s_hi
        assert st.w1 < 5e-4


def test_lambda_search_at_the_previous_period_end():
    res = calibrate(_truth(0.0, n=400_000), _cfg(n_paths=100_000, seed=5, lam=None), shape=SHAPE)
    trials = trials_table(res)
    assert set(CouplingConfig.lam_scan) <= set(trials["lam"])
    assert (trials["source"] == "search").any()
    assert res.lam == trials.loc[trials["sum_w1"].idxmin(), "lam"]               # the best trial is kept
    assert 0.0 <= res.lam <= 0.25
    assert sum(st.w1 for st in res.steps[1:]) == pytest.approx(trials["sum_w1"].min())


def _ndx_like(cfg, Ts=(0.0717, 0.155)):
    return [marginal_from_smile([0.23 - 0.034 * (0.0717 / T) ** 0.5, 0.045, 0.037, 0.010], T, 100.0, 0.7, cfg=cfg)
            for T in Ts]


def test_first_step_is_the_market_cut_at_z():
    cfg = CouplingConfig(n_paths=400_000, seed=8)
    first = _ndx_like(cfg)[0]
    u1 = np.random.default_rng(8).random(cfg.n_paths)
    z1, shift, mass = first_step(first, u1, cfg)
    k_cut, _ = strike_of_z(first.smile, np.array([4.0, -4.0]), first.smile_w, first.T)
    assert k_cut[0] + shift <= z1.min() and z1.max() <= k_cut[1] + shift          # nothing beyond |z| = 4
    assert 1.0 - mass < 2 * norm.sf(4.0) * 3                                       # only the far tails are dropped
    assert 0.0 < abs(shift) < 1e-3                                                 # a small shift
    assert np.mean(np.exp(z1)) == pytest.approx(1.0, abs=3 * np.std(np.exp(z1)) / np.sqrt(cfg.n_paths))
    z_all, shift0, mass0 = first_step(first, u1, replace(cfg, z1_cut=None))
    assert shift0 == 0.0 and mass0 == 1.0 and z_all.min() < z1.min()


def test_flat_smiles_end_to_end():
    cfg = CouplingConfig(n_paths=50_000, seed=3, lam=0.5)
    marginals = [marginal_from_smile([0.2, 0.0, 0.0, 0.0], T, 100.0, 0.7, cfg=cfg) for T in (0.08, 0.16, 0.25)]
    res = calibrate(marginals, cfg)
    assert abs(res.shape.s) < 0.15 and res.shape.kappa < 0.5          # a normal marginal: near-normal shape
    assert res.Y.shape == res.H.shape == (50_000, 3)
    for st in res.steps[1:]:
        assert st.cond_atm_vol == pytest.approx(0.2, abs=0.01)
        assert st.vol_rmse < 0.3
    assert np.mean(np.exp(res.Y[:, -1])) == pytest.approx(1.0, abs=0.005)


def test_mgf_guard_binding_at_the_fit_raises():
    # NDX-like skew with no cut and no clip: W1 pushes c until the most extreme path's sigma sits on a - b
    cfg = CouplingConfig(n_paths=50_000, seed=3, lam=0.0, z1_cut=None, h_clip_sd=None)
    with pytest.raises(chain.MgfDomainError, match="MGF guard binds"):
        calibrate(_ndx_like(cfg), cfg)
    allowed = replace(cfg, mgf_bind_margin=None)                                   # diagnostics: accepted, labelled
    st = calibrate(_ndx_like(allowed), allowed).steps[1]
    assert st.status.startswith("MGF guard binds") and st.mgf_ratio > 0.99
