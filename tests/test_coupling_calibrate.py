"""Calibration against 'market' marginals the model itself produced.

What the marginals identify: with lambda known, (v0_k, c_k) come back closely. lambda itself is only weakly
identified by the trimmed W1 of the marginals (a true 0.6 is fitted near 0.2, a true 1.0 near 0.6; the true
parameters do not minimise the objective on finite samples), so only its search mechanics and the lambda = 0
end are tested.
"""
from __future__ import annotations

import numpy as np
import pytest

from vol_fitter.coupling import (CouplingConfig, calibrate, chain, marginal_from_samples, marginal_from_smile, nig,
                                 trials_table)

SHAPE = nig.shape_from_moments(-1.2, 4.0)
TAUS = (0.08, 0.09, 0.08, 0.085)
V0 = (0.004, 0.0045, 0.004)
C = (-4.0, -3.0, -3.5)


def _truth(lam: float, n=600_000, seed=99):
    rng = np.random.default_rng(seed)
    z = 0.06 * nig.sample(SHAPE, rng, n)
    z += -np.log(np.mean(np.exp(z)))                 # step 1 a martingale
    ys, h = [z.copy()], np.zeros(n)
    for v0, c in zip(V0, C):
        h = chain.next_memory(h, z, lam)
        z, _, _ = chain.propagate(h, nig.sample(SHAPE, rng, n), v0, c, SHAPE)
        ys.append(ys[-1] + z)
    return [marginal_from_samples(y, t) for y, t in zip(ys, np.cumsum(TAUS))]


def test_recovers_v0_and_c_at_known_lambda():
    res = calibrate(_truth(0.6), CouplingConfig(n_paths=200_000, seed=5), shape=SHAPE, lam=0.6)
    assert res.lam == 0.6 and not res.trials
    for st, v0, c in zip(res.steps[1:], V0, C):
        assert st.status == "ok"
        assert st.v0 == pytest.approx(v0, rel=0.05), f"step {st.k}"
        assert st.c == pytest.approx(c, rel=0.2), f"step {st.k}"
        assert st.w1 < 5e-4
    assert res.H[:, 1] == pytest.approx(res.Z[:, 0])                              # h_2 = Z_1
    assert res.H[:, 2] == pytest.approx(0.6 * res.H[:, 1] + res.Z[:, 1])


def test_lambda_search_at_the_previous_period_end():
    res = calibrate(_truth(0.0, n=400_000), CouplingConfig(n_paths=100_000, seed=5), shape=SHAPE)
    trials = trials_table(res)
    assert set(CouplingConfig.lam_scan) <= set(trials["lam"])
    assert (trials["source"] == "search").any()
    assert res.lam == trials.loc[trials["sum_w1"].idxmin(), "lam"]               # the best trial is kept
    assert 0.0 <= res.lam <= 0.25
    assert sum(st.w1 for st in res.steps[1:]) == pytest.approx(trials["sum_w1"].min())


def test_flat_smiles_end_to_end():
    cfg = CouplingConfig(n_paths=50_000, seed=3)
    marginals = [marginal_from_smile([0.2, 0.0, 0.0, 0.0], T, 100.0, 0.7, cfg=cfg) for T in (0.08, 0.16, 0.25)]
    res = calibrate(marginals, cfg, lam=0.5)
    assert abs(res.shape.s) < 0.15 and res.shape.kappa < 0.5          # a normal marginal: near-normal shape
    assert res.Y.shape == res.H.shape == (50_000, 3)
    for st in res.steps[1:]:
        assert st.cond_atm_vol == pytest.approx(0.2, abs=0.01)
        assert st.vol_rmse < 0.3
    assert np.mean(np.exp(res.Y[:, -1])) == pytest.approx(1.0, abs=0.005)


def _ndx_like(cfg):
    return [marginal_from_smile([0.23 - 0.034 * (0.0717 / T) ** 0.5, 0.045, 0.037, 0.010], T, 100.0, 0.7, cfg=cfg)
            for T in (0.0717, 0.155)]


def test_mgf_guard_binding_at_the_fit_raises():
    # NDX-like skew: W1 pushes c until the most extreme path's sigma sits on a - b
    cfg = CouplingConfig(n_paths=50_000, seed=3)
    with pytest.raises(chain.MgfDomainError, match="binds at the fit"):
        calibrate(_ndx_like(cfg), cfg, lam=0.0)
    allowed = CouplingConfig(n_paths=50_000, seed=3, mgf_bind_margin=None)        # diagnostics: accepted, labelled
    st = calibrate(_ndx_like(allowed), allowed, lam=0.0).steps[1]
    assert st.status == "mgf guard binds" and st.mgf_ratio > 0.99
