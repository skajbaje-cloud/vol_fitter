"""Rate curves without LSEG or a database: compounding, settlement dates, clocks, and what makes a snap usable."""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from vol_fitter.rates import CurveDef, CurvePoint, CurveView, SettleClock
from vol_fitter.rates.lseg_curve import CurveBackfill, CurveSnapper, build_points, zero_rate
from vol_fitter.rates.settle import from_market, to_market

DAY = date(2026, 12, 24)
# LSEG's SOFR zero curve for 24 Dec 2026: tenor -> (yield %, maturity, its own discount factor)
LSEG = {
    "ON": (4.338690, 20261228, 0.999535),
    "1W": (4.385523, 20270105, 0.998590),
    "1M": (4.346282, 20270129, 0.995813),
    "2M": (4.436408, 20270301, 0.992064),
    "3M": (4.491968, 20270329, 0.988629),
    "6M": (4.649441, 20270629, 0.976986),
    "9M": (4.750616, 20270929, 0.965145),
    "1Y": (4.801136, 20271229, 0.953575),
    "1Y3M": (4.823391, 20280329, 0.942360),
    "1Y6M": (4.820887, 20280629, 0.931271),
    "1Y9M": (4.804961, 20280929, 0.920531),
    "2Y": (4.783400, 20281229, 0.910200),
    "2Y3M": (4.762344, 20290329, 0.900183),
    "2Y6M": (4.743809, 20290629, 0.890084),
    "2Y9M": (4.727826, 20290928, 0.880229),
    "3Y": (4.713339, 20291231, 0.870183),
    "4Y": (4.667742, 20301230, 0.832574),
    "5Y": (4.647486, 20311229, 0.796317),
}
SOFR = CurveDef("USD", "SOFR", "USDSROIS{tenor}Z=R", tuple(LSEG), curve_id=1)
NY = "America/New_York"


def _points():
    points, problem = build_points(SOFR, DAY, {t: v[:2] for t, v in LSEG.items()})
    assert problem is None
    return points


def test_annual_yields_give_lsegs_own_discount_factors():
    for p in _points():
        assert np.exp(-p.zero_rate * p.tenor_years) == pytest.approx(LSEG[p.tenor][2], abs=1.1e-6)   # all it prints
    year, two = (DAY, date(2027, 12, 24)), (DAY, date(2028, 12, 24))
    assert zero_rate(5.0, "annual", *year) == pytest.approx(np.log(1.05))
    assert zero_rate(5.0, "annual", *two) == pytest.approx(np.log(1.05) * 730 / 731)     # 29 Feb 2028 isn't counted
    assert zero_rate(5.0, "continuous", *two) == 0.05
    with pytest.raises(ValueError):
        zero_rate(5.0, "monthly", *year)


@pytest.mark.parametrize("day, settles", [
    ("2026-12-24", "2026-12-28"),        # Christmas, then a weekend
    ("2026-12-31", "2027-01-04"),
    ("2027-03-25", "2027-03-29"),        # Good Friday
    ("2027-10-08", "2027-10-12"),        # Columbus Day: the exchange is open, banks aren't
    ("2026-11-10", "2026-11-12"),        # Veterans Day
    ("2029-11-09", "2029-11-13"),        # Veterans Day on a Sunday, kept on Monday
])
def test_settlement_is_the_next_bank_and_exchange_day(day, settles):
    assert SettleClock.settle(date.fromisoformat(day)) == date.fromisoformat(settles)


def test_tau_counts_settlement_days():
    c = SettleClock()
    assert c.tau(date(2026, 12, 30), DAY) == pytest.approx(3 / 365)     # 28 Dec -> 31 Dec
    assert c.tau(date(2026, 12, 31), DAY) == pytest.approx(7 / 365)     # 28 Dec -> 4 Jan: one trade day, four days' carry
    assert c.tau(DAY, DAY) == 0.0


def test_market_date_across_midnight_in_hong_kong():
    clock = SettleClock(machine_tz="Asia/Hong_Kong")
    assert clock.market_date(datetime(2026, 12, 25, 4, 15)) == DAY                   # 15:15 the day before in New York
    assert clock.market_date(datetime(2026, 12, 24, 22, 45)) == DAY
    hk = "Asia/Hong_Kong"
    assert from_market(datetime(2026, 12, 24, 17), NY, hk) == datetime(2026, 12, 25, 6)
    assert from_market(datetime(2026, 7, 1, 17), NY, hk) == datetime(2026, 7, 2, 5)    # summer time
    assert to_market(from_market(datetime(2026, 7, 1, 17), NY), NY) == datetime(2026, 7, 1, 17)   # this machine's zone


def test_zero_rate_to_an_expiry():
    flat = [CurvePoint("1M", date(2027, 1, 24), 1 / 12, 0, 0.04), CurvePoint("5Y", date(2031, 12, 24), 5.0, 0, 0.04)]
    v = CurveView(flat, DAY)
    assert v.z(date(2027, 6, 18)) == pytest.approx(0.04) and v.z(date(2036, 6, 18)) == pytest.approx(0.04)
    assert v.z(DAY) == pytest.approx(0.04)
    v = CurveView(_points(), DAY)
    t = date(2027, 12, 17)
    a, b = SettleClock.settle(DAY), SettleClock.settle(t)
    assert np.exp(-v.z(t) * v.clock.tau(t, DAY)) == pytest.approx(v.df_to(b) / v.df_to(a), rel=1e-12)
    with pytest.raises(ValueError):
        CurveView([], DAY)


class _Live:
    """LSEG's live reply: text value dates, timestamps for maturities."""
    def __init__(self, value_date="2026-12-24", drop=()):
        self.value_date, self.drop = value_date, drop

    def get_with_retry(self, rics, fields):
        assert fields == ["PRIMACT_1", "MATUR_DATE", "VALUE_DT1"]
        return pd.DataFrame([{"Instrument": SOFR.ric(t), "PRIMACT_1": pd.NA if t in self.drop else LSEG[t][0],
                              "MATUR_DATE": pd.Timestamp(str(LSEG[t][1])), "VALUE_DT1": self.value_date}
                             for t in reversed(LSEG)])


NOON = from_market(datetime(2026, 12, 24, 12, 0), NY)


def test_live_snap_is_ok_when_complete_and_current():
    s = CurveSnapper(_Live()).snap(SOFR, NOON)
    assert (s.status, s.reason, s.source, s.value_date, s.snap_ts) == ("ok", None, "live", DAY, NOON)
    assert [p.tenor for p in s.points] == list(LSEG) and s.points[7].zero_rate == pytest.approx(np.log(1.04801136))
    assert CurveSnapper(_Live("2026-12-25")).snap(SOFR, NOON).status == "ok"     # LSEG's date rolls at midnight London


def test_live_snap_refused_when_old_or_incomplete():
    s = CurveSnapper(_Live("2026-12-23")).snap(SOFR, NOON)
    assert s.status == "stale" and "2026-12-23" in s.reason
    s = CurveSnapper(_Live(drop=("6M", "2Y"))).snap(SOFR, NOON)
    assert s.status == "failed" and s.reason == "no value for 6M, 2Y" and len(s.points) == len(LSEG) - 2
    assert CurveSnapper(_Live(drop=tuple(LSEG)[:17])).snap(SOFR, NOON).reason == "no value for 17 of 18 tenors"
    s = CurveSnapper(_Live(None)).snap(SOFR, NOON)
    assert s.status == "failed" and "value date" in s.reason
    _, problem = build_points(SOFR, date(2026, 12, 29), {t: v[:2] for t, v in LSEG.items()})
    assert "increasing order" in problem


class _History:
    """Three days: one complete, one with a hole, and today's, which hasn't closed."""
    def history(self, rics, fields, start, end):
        self.asked = start
        days = pd.to_datetime(["2026-12-22", "2026-12-23", "2026-12-24"])
        cols = {}
        for t in LSEG:
            cols[(SOFR.ric(t), "ZERO_YLD1")] = pd.array([LSEG[t][0], pd.NA if t == "9M" else LSEG[t][0], LSEG[t][0]], "Float64")
            cols[(SOFR.ric(t), "MATUR_DATE")] = pd.array([LSEG[t][1]] * 3, "Int64")
        return pd.DataFrame(cols, index=days)


def test_backfill_keeps_complete_closed_days_stamped_at_the_end_of_the_day():
    snaps, left_out = CurveBackfill(_History()).run(SOFR, date(2026, 12, 1), DAY, now=NOON)
    assert [s.value_date for s in snaps] == [date(2026, 12, 22)] and left_out == ["2026-12-23: no value for 9M"]
    s = snaps[0]
    assert s.snap_ts == from_market(datetime(2026, 12, 22, 17), NY) and (s.source, s.origin, s.status) == ("daily", "backfill", "ok")
    assert s.points[0].maturity == date(2026, 12, 28) and s.points[0].tenor_years == pytest.approx(6 / 365)
    source = _History()
    CurveBackfill(source).run(SOFR, date(2026, 12, 23), DAY, now=NOON)
    assert source.asked == date(2026, 12, 16)          # LSEG's first day comes back in part, so it's never one we keep
    after_close = from_market(datetime(2026, 12, 24, 17, 1), NY)
    assert len(CurveBackfill(_History()).run(SOFR, DAY, DAY, now=after_close)[0]) == 1


def test_backfill_with_no_history_says_so():
    class Empty:
        def history(self, *a):
            return pd.DataFrame()
    snaps, left_out = CurveBackfill(Empty()).run(SOFR, DAY, DAY)
    assert snaps == [] and "no history" in left_out[0]
