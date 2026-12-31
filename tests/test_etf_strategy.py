"""Strategy scripts and the engine that runs them on the parent's paths (no database, no coupling fit)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from vol_fitter.etf.book import dates_needed, expected_nav, run_strategy
from vol_fitter.etf.dates import check_calls, live_calls, missing_sales, trade_dates
from vol_fitter.etf.grid import Carry
from vol_fitter.etf.parent import preceding_session
from vol_fitter.etf.strategy import Call, CoveredCall, Strategy, StrategyError, fridays, load_strategy, safe_name, script_path

REPO = Path(__file__).resolve().parents[1]
ASOF = date(2027, 1, 4)                      # a Monday
D1, E1, E2 = date(2027, 1, 8), date(2027, 1, 13), date(2027, 1, 15)


class Weekly(Strategy):
    """Short 10% of the holding at 100, and sells as much at the money each Friday for a week."""
    calls = [Call(-0.1, 100.0, E1)]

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
    assert gpiq.fee == 0.0029 and (gpiq.sell, gpiq.every, gpiq.weeks, gpiq.strike) == (0.05, "week", 4, 1.0)
    assert isinstance(gpiq, CoveredCall) and gpiq.script_doc.startswith("GPIQ")
    head = "from datetime import date, datetime\nfrom vol_fitter.etf.strategy import Call, CoveredCall\n\nclass F(CoveredCall):\n"
    for line, message in (("calls = [(-0.05, 100.0, date(2027, 1, 8))]", "list of Call"), ("book_date = datetime(2027, 1, 8)", "book_date must be"),
                          ("calls = [Call(-0.05, 100.0, '2027-01-08')]", "list of Call")):
        (tmp_path / "typed.py").write_text(head + f"    {line}\n")
        with pytest.raises(StrategyError, match=message):
            load_strategy(tmp_path / "typed.py")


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


def test_expected_nav_falls_by_the_dividends_paid():
    run = run_strategy(Hold(), FakeFund(), _carry(), [], [E2], preceding_session(None), [(E1, 2.0)], price=50.0)
    assert expected_nav(run.nav0, run.payouts, _carry(), 0.0, E2, ex_today=True) == pytest.approx(100 - 4)


# ---- what the script lists against the close ----

NY = preceding_session("America/New_York")


class Fund(CoveredCall):
    sell = 0.05


def _fund(book_date, *calls) -> Fund:
    f = Fund()
    f.book_date, f.calls = book_date, list(calls)
    return f


def test_expired_calls_drop_out():
    f = _fund(date(2026, 12, 31), Call(-0.05, 600.0, date(2026, 12, 24)), Call(-0.05, 610.0, date(2027, 1, 1)), Call(-0.05, 620.0, date(2027, 1, 8)))
    assert [c.strike for c in live_calls(f, date(2026, 12, 30), NY)] == [610.0, 620.0]
    assert [c.strike for c in live_calls(f, date(2026, 12, 31), NY)] == [620.0]     # New Year's Day settles on the 31st


def test_sales_since_book_date_are_missing():
    f = _fund(date(2026, 12, 18))
    assert missing_sales(f, date(2026, 12, 23), NY) == []
    assert missing_sales(f, date(2026, 12, 24), NY) == [date(2026, 12, 24)]                          # Christmas is a Friday
    assert missing_sales(f, date(2027, 1, 8), NY) == [date(2026, 12, 24), date(2026, 12, 31), date(2027, 1, 8)]
    assert missing_sales(_fund(date(2026, 12, 31)), date(2027, 1, 7), NY) == []
    assert missing_sales(_fund(date(2027, 1, 8)), date(2027, 1, 7), NY) == []                        # listed ahead of the close


def test_a_sale_already_listed_is_not_simulated():
    """The calls were updated on Friday the 8th, before that day's close was fetched: the run starts on the 7th."""
    close, surface = date(2027, 1, 7), [date(2027, 1, 29)]
    assert trade_dates(_fund(date(2026, 12, 31)), close, surface, NY) == [date(2027, 1, 8), date(2027, 1, 15), date(2027, 1, 22)]
    assert trade_dates(_fund(date(2027, 1, 8)), close, surface, NY) == [date(2027, 1, 15), date(2027, 1, 22)]


def test_monthly_sales_are_on_third_fridays():
    f = Fund()
    f.every = "month"
    assert f.trade_dates(date(2027, 1, 15), date(2027, 4, 16)) == [date(2027, 2, 19), date(2027, 3, 19), date(2027, 4, 16)]
    f.every = "quarter"
    with pytest.raises(StrategyError, match="isn't known"):
        f.trade_dates(date(2027, 1, 15), date(2027, 4, 16))


def test_calls_in_the_wrong_units_are_refused():
    close, today = date(2027, 1, 7), date(2027, 1, 8)
    check = lambda f: check_calls(f, close, today, 677.9, NY)
    check(_fund(date(2027, 1, 8), Call(-0.05, 657.5, date(2027, 1, 22))))
    check(_fund(date(2027, 1, 8), Call(-0.05, 0.97, date(2027, 1, 4))))                              # expired: not used
    for f, message in ((_fund(None), "set book_date"), (_fund(date(2027, 1, 9)), "in the future"),
                       (_fund(today, Call(-0.05, 0.97, date(2027, 1, 22))), "parent's dollars"),      # a fraction of spot, as scripts used to have
                       (_fund(today, Call(-0.05, 27400.0, date(2027, 1, 22))), "parent's dollars"),   # NDX's
                       (_fund(today, Call(-4.85, 657.5, date(2027, 1, 22))), "weight")):
        with pytest.raises(StrategyError, match=message):
            check(f)
