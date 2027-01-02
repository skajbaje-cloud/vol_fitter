"""Standardised NIG: (s, kappa) <-> parameters, moments, MGF, sampling, admissibility, W1 fit."""
from __future__ import annotations

import numpy as np
import pytest
from scipy.integrate import quad
from scipy.stats import kurtosis, skew

from vol_fitter.coupling import CouplingError, marginal_from_samples, nig

SHAPES = [(0.0, 1.0), (-1.0, 4.0), (-1.74, 7.96), (0.5, 2.0)]


@pytest.mark.parametrize("s,kappa", SHAPES)
def test_moment_round_trip(s, kappa):
    sh = nig.shape_from_moments(s, kappa)
    mean, var, sk, ku = nig.moments(sh.a, sh.b, sh.delta, sh.m)
    assert (mean, var, sk, ku) == pytest.approx((0.0, 1.0, s, kappa), abs=1e-12)


@pytest.mark.parametrize("s,kappa", SHAPES)
def test_pdf_has_the_moments(s, kappa):
    sh = nig.shape_from_moments(s, kappa)
    mom = [quad(lambda x, p=p: x ** p * nig.pdf(sh, x), -np.inf, np.inf, limit=400)[0] for p in range(5)]
    assert mom[0] == pytest.approx(1.0, abs=1e-8)
    assert mom[1] == pytest.approx(0.0, abs=1e-8)
    assert mom[2] == pytest.approx(1.0, abs=1e-8)
    assert mom[3] == pytest.approx(s, abs=1e-6)
    assert mom[4] - 3.0 == pytest.approx(kappa, abs=1e-5)


@pytest.mark.parametrize("s,kappa", SHAPES)
def test_samples_match_moments_and_mgf(s, kappa):
    sh = nig.shape_from_moments(s, kappa)
    x = nig.sample(sh, np.random.default_rng(7), 2_000_000)
    assert x.mean() == pytest.approx(0.0, abs=0.003)
    assert x.var() == pytest.approx(1.0, abs=0.006)
    assert skew(x) == pytest.approx(s, abs=0.08)
    assert kurtosis(x) == pytest.approx(kappa, rel=0.15, abs=0.05)
    for u in (0.05, 0.3, -0.3):
        e = np.exp(u * x)
        assert float(nig.mgf(sh, u)) == pytest.approx(e.mean(), abs=4 * e.std() / np.sqrt(len(x)))


@pytest.mark.parametrize("s,kappa", [(0.0, 0.0), (1.0, 4.0 / 3.0), (-1.5, 3.0), (-1.0, 1.6)])
def test_inadmissible_shape_raises(s, kappa):
    # kappa <= 4 s^2 / 3 (the spec's bound) and 4/3 s^2 < kappa <= 5/3 s^2 (where |b| >= a) both raise
    with pytest.raises(CouplingError, match="excess kurtosis"):
        nig.shape_from_moments(s, kappa)


def test_mgf_outside_domain_raises():
    sh = nig.shape_from_moments(-1.0, 4.0)
    with pytest.raises(CouplingError, match="MGF"):
        nig.mgf(sh, sh.a - sh.b + 1e-9)


def test_quantile_matches_samples():
    sh = nig.shape_from_moments(-1.2, 5.0)
    u = np.array([0.005, 0.1, 0.5, 0.9, 0.995])
    x = nig.sample(sh, np.random.default_rng(3), 2_000_000)
    assert nig.quantile(sh, u) == pytest.approx(np.quantile(x, u), abs=0.02)


def test_w1_fit_recovers_shape():
    sh = nig.shape_from_moments(-1.2, 5.0)
    y = 0.01 + 0.05 * nig.sample(sh, np.random.default_rng(4), 1_000_000)
    fit, mean, sd, w1 = nig.fit_nig(marginal_from_samples(y, 0.08))
    assert (mean, sd) == pytest.approx((0.01, 0.05), rel=0.05, abs=1e-3)
    assert fit.s == pytest.approx(-1.2, abs=0.15)
    assert fit.kappa == pytest.approx(5.0, rel=0.25)
    assert w1 < 2e-4


def test_width_for_a_given_shape():
    sh = nig.shape_from_moments(-1.2, 5.0)
    marg = marginal_from_samples(0.01 + 0.05 * nig.sample(sh, np.random.default_rng(4), 1_000_000), 0.08)
    assert nig.fit_width(marg, sh) == pytest.approx(0.05, rel=0.01)
    fit, _, sd, _ = nig.fit_nig(marg)
    assert nig.fit_width(marg, fit) == pytest.approx(sd, rel=1e-3)                         # fit_nig's own, when the shape is its
