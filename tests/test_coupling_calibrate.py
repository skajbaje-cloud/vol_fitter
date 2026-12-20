"""Calibration recovers known (v0, beta) from 'market' marginals the model itself produced."""
from __future__ import annotations

import numpy as np
import pytest

from vol_fitter.coupling import CouplingConfig, calibrate, chain, marginal_from_samples, marginal_from_smile, nig

SHAPE = nig.shape_from_moments(-1.2, 4.0)
TAUS = (0.08, 0.09, 0.08)
V0 = (0.004, 0.0045)
TILT = (-0.6, -0.4)         # beta as a share of the steepest beta the positivity guard allows


def _truth(n=1_000_000, seed=99):
    rng = np.random.default_rng(seed)
    z = 0.06 * nig.sample(SHAPE, rng, n)
    z += -np.log(np.mean(np.exp(z)))                 # step 1 a martingale
    ys, betas = [z.copy()], []
    for v0, tilt in zip(V0, TILT):
        beta = tilt * v0 / (z.max() - z.mean())
        betas.append(beta)
        z = chain.propagate(z, nig.sample(SHAPE, rng, n), v0, beta, SHAPE)
        ys.append(ys[-1] + z)
    T = np.cumsum(TAUS)
    return [marginal_from_samples(y, t) for y, t in zip(ys, T)], betas


def test_recovers_v0_and_beta():
    marginals, betas = _truth()
    res = calibrate(marginals, CouplingConfig(n_paths=200_000, seed=5), shape=SHAPE)
    for st, v0, beta in zip(res.steps[1:], V0, betas):
        assert st.status == "ok"
        assert st.v0 == pytest.approx(v0, rel=0.08), f"step {st.k}"
        assert st.beta == pytest.approx(beta, rel=0.35, abs=0.1 * abs(beta)), f"step {st.k}"
        assert st.w1 < 1e-3


def test_flat_smiles_end_to_end():
    cfg = CouplingConfig(n_paths=50_000, seed=3)
    marginals = [marginal_from_smile([0.2, 0.0, 0.0, 0.0], T, 100.0, 0.7, cfg=cfg) for T in (0.08, 0.16, 0.25)]
    res = calibrate(marginals, cfg)
    assert abs(res.shape.s) < 0.15 and res.shape.kappa < 0.5          # a normal marginal: near-normal shape
    assert res.Y.shape == (50_000, 3)
    for st in res.steps[1:]:
        assert st.cond_atm_vol == pytest.approx(0.2, abs=0.01)
        assert st.vol_rmse < 0.3
    assert np.mean(np.exp(res.Y[:, -1])) == pytest.approx(1.0, abs=0.005)
