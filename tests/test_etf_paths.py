"""The fund grid's NDX paths: monthly laws split into NIG pieces, and the conditional call tables built on them."""
from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from scipy.stats import skew

from vol_fitter.coupling import nig
from vol_fitter.coupling.conditional import conditional_call
from vol_fitter.coupling.models import StepFit
from vol_fitter.etf.grid import MonthlyFit, interpolate_params
from vol_fitter.etf.paths import ForwardSim, MonthLaws, schedule, simulate

SHAPE = nig.shape_from_moments(-1.7, 8.0)
STEP2 = StepFit(k=2, expiry=None, tau=0.08, v0=0.0036, c=-8.0, h_mean=0.0, h_norm=1.0, w1=0.0, vol_rmse=0.0,
                vol_max=0.0, h_lo=-0.2, h_hi=0.2)
STEP1 = StepFit(k=1, expiry=None, tau=0.08, v0=float("nan"), c=float("nan"), h_mean=0.0, h_norm=1.0, w1=0.0,
                vol_rmse=0.0, vol_max=0.0)
LAWS = MonthLaws((STEP1, STEP2), SHAPE, sigma1=0.055, lam=0.35)


def test_schedule_cuts_months_at_nodes():
    pieces = schedule([20, 40], [5, 20, 30, 40])
    assert [(p.month, p.w, p.node, p.month_end) for p in pieces] == [
        (1, 0.25, 0, False), (1, 0.75, 1, True), (2, 0.5, 2, False), (2, 0.5, 3, True)]


def test_schedule_adds_month_ends_between_nodes():
    pieces = schedule([20, 40], [10, 30])
    assert [(p.month, p.w, p.node, p.month_end) for p in pieces] == [
        (1, 0.5, 0, False), (1, 0.5, None, True), (2, 0.5, 1, False)]


def test_pieces_add_up_to_the_month_law():
    """Month 1 in four pieces vs in one: same variance and skew, and a martingale."""
    n = 400_000
    split = simulate(schedule([20], [2, 5, 12, 20]), LAWS, 4, n, seed=1).Y[:, -1]
    whole = simulate(schedule([20], [20]), LAWS, 1, n, seed=2).Y[:, -1]
    assert np.mean(np.exp(split)) == pytest.approx(1.0, abs=1e-3)
    assert np.std(split) == pytest.approx(np.std(whole), rel=0.01)
    assert skew(split) == pytest.approx(skew(whole), abs=0.15)


@pytest.mark.parametrize("h0", [-0.1, 0.0, 0.08])
def test_one_month_table_matches_the_exact_conditional_call(h0):
    """From a month end to the next, in two pieces: the table equals the step's exact conditional call."""
    pieces = schedule([20, 40], [20, 30, 40])
    sim = ForwardSim(pieces, LAWS, n_inner=200_000, n_h=9, n_g=3)
    h_outer = np.linspace(-0.15, 0.15, 101)
    tab = sim.table(0, 2, h_outer, 0.35 * h_outer)
    for k in (-0.05, 0.0, 0.04):
        exact = conditional_call(STEP2, SHAPE, h0, k)
        assert tab(h0, 0.35 * h0, k) == pytest.approx(exact, rel=0.02, abs=2e-4)


def test_interpolation_is_linear_in_total_atm_variance():
    a = MonthlyFit(date(2027, 1, 15), 0.1, 100.0, 0.99, (0.20, 0.04, 0.03, 0.01), 0.7)
    b = MonthlyFit(date(2027, 2, 19), 0.2, 100.0, 0.98, (0.24, 0.06, 0.05, 0.02), 0.7)
    p, w = interpolate_params([a, b], 0.15)
    assert p[0] ** 2 * 0.15 == pytest.approx(0.5 * (0.04 * 0.1 + 0.0576 * 0.2))
    assert p[1:] == pytest.approx((0.05, 0.04, 0.015)) and w == 0.7
    assert interpolate_params([a, b], 0.05)[0] == a.params
