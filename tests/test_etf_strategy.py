"""Strategy scripts and the engine that runs them on the parent's paths (no database, no coupling fit)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from vol_fitter.etf.book import dates_needed, run_strategy, trade_dates
from vol_fitter.etf.grid import Carry
from vol_fitter.etf.parent import preceding_session
from vol_fitter.etf.strategy import Call, Strategy, StrategyError, fridays, load_strategy, safe_name, script_path

REPO = Path(__file__).resolve().parents[1]
ASOF = date(2027, 1, 4)                      # a Monday
D1, E1, E2 = date(2027, 1, 8), date(2027, 1, 13), date(2027, 1, 15)


class Weekly(Strategy):
    """Short 10% of the holding at the money, sold Fridays for a week."""
    def portfolio(self):
        return [Call(-0.1, 1.0, E1)]

    def trade_dates(self, start, end):
        return fridays(start, end)

    def trade(self, book):
        book.sell_call(notional=0.1 * book.equity, strike=book.spot, expiry=book.friday(1))


class FakeFund:
    """Two paths with set spots; a call is worth its intrinsic value plus 2 before expiry."""
    nodes = [D1, E1, E2]
    S = {D1: [100.0, 100.0], E1: [120.0, 80.0], E2: [120.0, 80.0]}
    Y = np.zeros((2, 3))

    def spot(self, j):
        return np.array(self.S[self.nodes[j]])

    def call(self, j, j2, K, S):
        return np.maximum(S - K, 0.0) + (2.0 if j2 > j else 0.0)


def _carry() -> Carry:
    """Spot 100, no rates, no dividends."""
    return Carry(ASOF, 100.0, np.array([0.0, 60.0]), np.log([100.0, 100.0]), np.zeros(2))


def test_fridays_and_names():
    assert fridays(date(2026, 12, 19), date(2027, 1, 8)) == [date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 8)]
    assert fridays(date(2027, 1, 8), date(2027, 1, 8)) == []
    assert safe_name("GPIQ.O") == "GPIQ_O" and script_path(".NDX", Path("s")).name == "_NDX.py"


def test_holiday_fridays_move_to_the_session_before():
    session = preceding_session("America/New_York")
    trades = trade_dates(Weekly(), date(2026, 12, 19), [date(2027, 1, 15)], session)
    assert trades == [date(2026, 12, 24), date(2026, 12, 31), date(2027, 1, 8)]      # Christmas, New Year's Day


def test_dry_run_finds_every_date():
    trades, nodes = dates_needed(Weekly(), _carry(), [E2], preceding_session(None))
    assert trades == [D1]
    assert nodes == [D1, E1, E2]                 # the trade, today's call's expiry, the sold call's expiry


def test_engine_settles_reinvests_and_marks():
    run = run_strategy(Weekly(), FakeFund(), _carry(), [D1], [E2], preceding_session(None))
    assert run.nav0 == pytest.approx(100 - 0.1 * 10)            # today's call: mean intrinsic at E1 = 10
    u = 1 + 0.1 * 2 / 100                                         # premium 2 on 10% reinvested at 100
    up = (u - 0.1 * 20 / 120 - 0.1 * 20 / 120) * 120              # both calls finish 20 in the money
    np.testing.assert_allclose(run.nav[:, 0], [up, u * 80])
    assert [r["trade"] for r in run.log] == [True, False, False]


def test_expiries_must_follow_from_dates():
    class PathDependent(Weekly):
        def trade(self, book):
            book.sell_call(notional=0.1 * book.equity, strike=book.spot, expiry=date(2027, 1, 14))
    with pytest.raises(StrategyError, match="isn't on the simulation grid"):
        run_strategy(PathDependent(), FakeFund(), _carry(), [D1], [E2], preceding_session(None))


def test_load_strategy(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("x = 1\n")
    with pytest.raises(StrategyError, match="exactly one Strategy"):
        load_strategy(bad)
    broken = tmp_path / "broken.py"
    broken.write_text("def (\n")
    with pytest.raises(StrategyError, match="SyntaxError"):
        load_strategy(broken)
    with pytest.raises(StrategyError, match="no strategy script"):
        load_strategy(tmp_path / "missing.py")
    gpiq = load_strategy(REPO / "strategies" / "GPIQ_O.py")
    assert gpiq.fee == 0.0029 and len(gpiq.portfolio()) == 4 and gpiq.script_doc.startswith("GPIQ")


class Hold(Strategy):
    """Holds the index, no options."""


def test_engine_pays_marked_dividends():
    carry, session = _carry(), preceding_session(None)
    _, nodes = dates_needed(Hold(), carry, [E2], session, [(E1, 2.0), (date(2027, 2, 1), 9.0)])
    assert nodes == [E1, E2]                     # the ex-date is a node; one past the last surface date isn't
    run = run_strategy(Hold(), FakeFund(), carry, [], [E2], session, [(E1, 2.0)], price=50.0)
    assert run.nav0 == 100.0 and run.scale == 0.5
    assert run.payouts == [(E1, 4.0)]            # 2 a share at a price of 50 = 4 index units at NAV 100
    np.testing.assert_allclose(run.nav[:, 0], [120 * 0.96, 80 * 0.96])     # 4% of the fund: 4 of an expected 100
    assert run.log[1]["date"] == E1 and run.log[1]["distributed_pct"] == pytest.approx(4.0)
    with pytest.raises(StrategyError, match="price"):
        run_strategy(Hold(), FakeFund(), carry, [], [E2], session, [(E1, 2.0)])


def test_carry_from_div_repo():
    from vol_fitter.div_repo import Curve, Div, DivRepo
    from vol_fitter.etf.coupled_report import expected_nav
    ex = date(2027, 2, 1)
    dr = DivRepo(ASOF, "USD", Curve((1.0,), (0.04,)), Curve((1.0,), (-0.01,)), (Div(ex, 1.5),))
    c = Carry.from_div_repo(dr, 100.0, date(2027, 6, 1))
    d = date(2027, 3, 15)
    t = (d - ASOF).days / 365
    assert c.source == "div_repo"
    assert c.forward(d) == pytest.approx(dr.forward(100.0, [d])[0], rel=1e-12)
    assert c.discount(d) == pytest.approx(np.exp(-0.04 * t), rel=1e-12)
    assert c.growth(d) == pytest.approx(np.exp(0.03 * t), rel=1e-12)          # a holder earns r + repo
    jump = c.div_index(ex) - c.div_index(date(2027, 1, 31))
    assert jump == pytest.approx(np.log(1 + 1.5 / c.forward(ex)), rel=1e-3)   # the dividend, reinvested
    run = run_strategy(Hold(), FakeFund(), _carry(), [], [E2], preceding_session(None), [(E1, 2.0)], price=50.0)
    assert expected_nav(run, _carry(), 0.0, E2) == pytest.approx(100 - 4)
