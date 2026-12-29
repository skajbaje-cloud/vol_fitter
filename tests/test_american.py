"""American pricing in vol_fitter: against carry_rlhf's own pricer, and made-up quotes read back."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from vol_fitter import config
from vol_fitter.american.forwards import ForwardSolver, _Expiry, pair_quotes
from vol_fitter.american.models import PairQuotes
from vol_fitter.american.source import price
from vol_fitter.american.tree import ExpiryTree
from vol_fitter.american.vols import AmericanVols
from vol_fitter.pricing.black76_pricer import Black76Pricer
from vol_fitter.rates import CurvePoint, CurveView, SettleClock

T0, LEVEL, REPO = date(2026, 12, 28), 676.3, 0.0045
CURVE = (CurvePoint("1M", date(2027, 1, 28), 31 / 365, 4.3, 0.0425), CurvePoint("5Y", date(2031, 12, 29), 5.0, 4.6, 0.0455))
VIEW = CurveView(CURVE, T0, SettleClock(machine_tz="America/New_York"), ((1.0, 0.0043),))
DIVS = [(date(2027 + (m > 12), (m - 1) % 12 + 1, 22), 0.8) for m in range(3, 25, 3)]
EXPIRIES = {date(2027, 1, 15): 0.05, date(2027, 6, 17): 0.47, date(2027, 12, 17): 0.965, date(2028, 12, 15): 1.96}
STRIKES = np.arange(420.0, 961.0, 20.0)


def _vol(K, F, T):
    return 0.2 - 0.12 * np.log(K / F) / np.sqrt(max(T, 0.25))


def _snapshot(divs=DIVS, repo=REPO, half=0.0) -> tuple[pd.DataFrame, dict]:
    """American quotes priced on the solver's own trees at a known level, repo and dividends."""
    solver, rows, trees = ForwardSolver(VIEW, divs, repo, EXPIRIES), [], {}
    for e, T in EXPIRIES.items():
        x = _Expiry(solver, PairQuotes(e, *[np.ones(1)] * 4))
        F = x.growth(repo) * (LEVEL - x.paid(repo).sum())
        trees[e] = tree = x.tree(F, LEVEL)[0]
        for is_call in (True, False):
            mid = AmericanVols(tree).price(STRIKES, _vol(STRIKES, F, T) * np.sqrt(T / tree.T), np.full(len(STRIKES), is_call))
            rows += [dict(expiry_date=e, T=T, strike=k, is_call=is_call, bid=m - half - 1e-7, ask=m + half + 1e-7, instrument=f"{e}{k}{is_call}") for k, m in zip(STRIKES, mid)]
    return pd.DataFrame(rows), trees



def test_prices_match_carry_rlhf():
    """Reference: carry_rlhf's LeisenReimerTree with 2001 steps, 28 Dec 2026."""
    t, b = np.array([0.24, 0.49, 0.74, 0.98]), 0.0465
    tree = lambda n: ExpiryTree(676.3, 0.97, 0.0505, b, t, np.array([0.81, 0.75, 1.18, 0.7]) * np.exp(-b * t), n)
    K, sigma = np.tile([500, 650, 700, 760, 900.0], 2), np.tile([0.30, 0.22, 0.19, 0.17, 0.18], 2)
    want = [204.9804, 85.4959, 52.1258, 24.8418, 5.1383, 10.3383, 35.3658, 51.7436, 87.9584, 223.7]
    got = lambda n: AmericanVols(tree(n)).price(K, sigma, np.arange(10) < 5)
    assert got(1001) == pytest.approx(want, abs=0.005)
    assert got(config.AMERICAN_TREE_STEPS) == pytest.approx(want, abs=0.07)       # as the fits use it: 0.03 vol points at most


def test_without_early_exercise_the_vol_is_black_76():
    """A call on a stock with no dividends is never exercised early."""
    vols, K, T = AmericanVols(ExpiryTree(100.0, 0.5, 0.05, 0.05, (), ())), np.array([70.0, 100.0, 130.0]), 0.5
    F, DF, call = 100 * np.exp(0.025), np.exp(-0.025), np.full(3, True)
    price_ = np.array([32.5, 7.1, 0.9])
    want = Black76Pricer.implied_vol(price_, np.full(3, F), K, np.full(3, T), np.full(3, DF), call)
    assert vols.implied(price_, K, call) == pytest.approx(want, abs=1e-7)


def test_vols_come_back_and_impossible_prices_have_none():
    tree = ExpiryTree(676.3, 1.96, 0.05, 0.046, [0.3, 1.2], [0.8, 0.8])
    vols, K = AmericanVols(tree), np.tile(np.arange(400.0, 1001.0, 50.0), 2)
    call, sigma = np.arange(len(K)) < len(K) / 2, np.linspace(0.12, 0.5, len(K))
    p = vols.price(K, sigma, call)
    got = vols.implied(p, K, call)
    has = p > vols.price(K, np.full(len(K), 2e-3), call) + 1e-3                    # deep puts worth only their exercise value have no vol
    assert has.sum() > 20 and got[has] == pytest.approx(sigma[has], abs=2e-5)
    assert np.isnan(vols.implied(np.array([1000 - 676.3 - 1.0, 700.0]), np.array([1000.0, 400.0]), np.array([False, True]))).all()


def test_the_forward_comes_back_without_early_exercise():
    q, trees = _snapshot()
    level, got = ForwardSolver(VIEW, DIVS, REPO, EXPIRIES).solve(pair_quotes(q))
    assert level == pytest.approx(LEVEL, abs=2e-3) and list(got) == list(EXPIRIES)
    for e, x in got.items():
        assert x.forward == pytest.approx(trees[e].forward, rel=2e-6) and x.repo == pytest.approx(REPO, abs=3e-5)
        assert (x.tree.forward, x.tree.discount) == pytest.approx((x.forward, VIEW.discount(e)), rel=1e-9)
    out = price(q, got)
    F = out["expiry_date"].map({e: t.forward for e, t in trees.items()})
    want = np.array([_vol(k, f, EXPIRIES[e]) for k, f, e in zip(out["strike"], F, out["expiry_date"])])
    exercise = np.where(out["is_call"], LEVEL - out["strike"], out["strike"] - LEVEL)
    ok = (out["bid"] - np.maximum(exercise, 0) > 0.05) & (out["bid_vega"] > 5)        # worth only its exercise value: no vol to read
    assert ok.sum() > 150 and np.abs(out["ask_iv"] - want)[ok].max() < 3e-4


def test_wrong_marks_move_the_forward_little():
    """The marks only place the early exercise: the forward is still the market's."""
    q, trees = _snapshot()
    _, got = ForwardSolver(VIEW, [(d, 1.3 * a) for d, a in DIVS], REPO + 0.002, EXPIRIES).solve(pair_quotes(q))
    assert max(abs(x.forward / trees[e].forward - 1) for e, x in got.items()) < 5e-4


def test_an_expiry_without_pairs_has_no_vols():
    q, _ = _snapshot()
    last = max(EXPIRIES)
    q = q[(q["expiry_date"] != last) | q["is_call"]]
    _, got = ForwardSolver(VIEW, DIVS, REPO, EXPIRIES).solve(pair_quotes(q))
    out = price(q, got)
    assert last not in got and out.loc[out["expiry_date"] == last, "bid_iv"].isna().all() and out.loc[out["expiry_date"] != last, "ask_iv"].notna().any()
