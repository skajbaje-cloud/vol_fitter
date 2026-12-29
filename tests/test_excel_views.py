"""The xl_* views on a real database, read as the SnM workbook reads them: rates, repos and the forwards they rebuild."""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from vol_fitter.db.excel_contract import VIEWS, create_views, refresh_reference_tables
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.rates import CurveDef, CurvePoint, CurveSnap, SpreadMark

EARLY, LATE = datetime(2026, 12, 21, 23, 15), datetime(2026, 12, 24, 23, 15)
NEAR, FAR = date(2027, 3, 19), date(2028, 6, 16)
TENORS = (("1M", 30 / 365), ("1Y", 1.0), ("3Y", 3.0))
SPREAD = ((0.5, 0.002), (2.0, 0.005))
SPOT = 100.0


def _snap(ts: datetime, value: date, zeros: tuple[float, ...]) -> CurveSnap:
    points = tuple(CurvePoint(t, (pd.Timestamp(value) + pd.Timedelta(days=round(x * 365))).date(), x, 100 * z, z)
                   for (t, x), z in zip(TENORS, zeros))
    return CurveSnap(ts, value, "daily", "ok", points, origin="backfill")


def _fit(nid: int, ts: datetime, expiry: date, forward: float, df: float, status: str = "ok", american: tuple | None = None) -> dict:
    fwd, disc = american or (None, None)
    return dict(name_id=nid, snapshot_ts=ts, expiry_date=expiry, T=0.5, forward=forward, discount_factor=df, sigma_atm=0.2, skew=0.0,
                kappa_put=0.0, kappa_call=0.0, fit_status=status, forward_source="american" if american else "implied", fit_forward=fwd,
                fit_discount_factor=disc)


@pytest.fixture(scope="module")
def views(repo):
    refresh_reference_tables(repo.engine)
    curve = repo.save_rate_curve(CurveDef("INR", "TEST", "I{tenor}=", tuple(t for t, _ in TENORS), enabled=False))
    repo.save_rate_snap(curve, _snap(datetime(2026, 12, 21, 6), date(2026, 12, 18), (0.04, 0.045, 0.05)))
    repo.save_rate_snap(curve, _snap(datetime(2026, 12, 24, 6), date(2026, 12, 23), (0.041, 0.046, 0.051)))
    repo.save_spread_mark(SpreadMark("INR", "OCC", datetime(2026, 12, 24, 13), SPREAD))
    ids = {n: repo.get_or_create_name_id(NameRecord(name=n, chain_ric=f"0#{n}", currency=c, timezone=z)) for n, c, z in
           (("XLM1", "INR", "Asia/Kolkata"), ("XLM2", "INR", "Asia/Kolkata"), ("XLA1", "AUD", "Australia/Sydney"), ("XLA2", "AUD", "Australia/Sydney"))}
    for n, ts in ((n, ts) for n in ids for ts in (EARLY, LATE)):
        repo.upsert_snapshot(SnapshotRecord(ids[n], ts, spot=SPOT))
    repo.upsert_maturity_params(pd.DataFrame([
        _fit(ids["XLM1"], EARLY, NEAR, 101.0, 1.02), _fit(ids["XLM1"], LATE, NEAR, 101.5, 1.02), _fit(ids["XLM1"], LATE, FAR, 105.0, 0.5, "failed"),
        _fit(ids["XLM2"], LATE, NEAR, 90.0, 1.1, "failed", (100.8, 0.99)), _fit(ids["XLM2"], LATE, FAR, 90.0, 1.1, "ok", (106.0, 0.93)),
        _fit(ids["XLA1"], LATE, FAR, 104.0, 0.94), _fit(ids["XLA2"], LATE, FAR, 103.0, 0.92), _fit(ids["XLA2"], LATE, NEAR, 101.0, 1.3)]))
    create_views(repo.engine)
    with repo.engine.connect() as conn:
        out = {k: pd.read_sql(text(f"SELECT * FROM {k}"), conn) for k in ("xl_fits", "xl_rates", "xl_repos")}
    yield out
    with repo.engine.begin() as conn:
        for v in VIEWS:
            conn.execute(text(f"DROP VIEW IF EXISTS `{v}`"))


def _curve(rates: pd.DataFrame, ccy: str, day: date) -> pd.Series:
    r = rates[(rates.ccy == ccy) & (rates.as_of_date == day)]
    return r.set_index("tenor").rate.astype(float).sort_index()


def _at(curve: pd.Series, day: date) -> float:
    """cZeroCurve.RateAt: linear in rate between pillars, flat beyond."""
    return float(np.interp(day.toordinal(), [d.toordinal() for d in curve.index], curve.to_numpy()))


def _forward(views, name: str, ts: datetime, expiry: date) -> float:
    ccy = views["xl_fits"].query("name == @name").ccy.iloc[0]
    q = views["xl_repos"].query("name == @name and as_of_ts == @ts").set_index("tenor").rate
    t = (expiry - ts.date()).days / 365
    return SPOT * np.exp((_at(_curve(views["xl_rates"], ccy, ts.date()), expiry) - q[expiry]) * t)


def test_marked_currency_has_the_curve_plus_the_spread(views):
    curve = _curve(views["xl_rates"], "INR", LATE.date())
    want = np.array([0.041, 0.046, 0.051]) + np.interp([x for _, x in TENORS], *zip(*SPREAD))
    assert np.allclose(curve, want, atol=1e-12)


def test_days_before_the_first_mark_use_it(views):
    want = np.array([0.04, 0.045, 0.05]) + np.interp([x for _, x in TENORS], *zip(*SPREAD))
    assert np.allclose(_curve(views["xl_rates"], "INR", EARLY.date()), want, atol=1e-12)


@pytest.mark.parametrize("name, ts, expiry, forward", [
    ("XLM1", EARLY, NEAR, 101.0), ("XLM1", LATE, NEAR, 101.5),          # put-call parity forwards on the marked curve
    ("XLM2", LATE, NEAR, 100.8), ("XLM2", LATE, FAR, 106.0),            # American: its own forwards, also where the smile failed
    ("XLA1", LATE, FAR, 104.0), ("XLA2", LATE, FAR, 103.0)])            # no marks: the average curve
def test_the_workbook_rebuilds_each_forward(views, name, ts, expiry, forward):
    assert _forward(views, name, ts, expiry) == pytest.approx(forward, abs=1e-7)


def test_failed_european_expiries_give_no_repo(views):
    assert set(views["xl_repos"].query("name == 'XLM1' and as_of_ts == @LATE").tenor) == {NEAR}


def test_unmarked_currency_averages_its_fits_and_drops_bad_ones(views):
    t = (FAR - LATE.date()).days / 365
    curve = _curve(views["xl_rates"], "AUD", LATE.date())
    assert list(curve.index) == [FAR]                                   # the 1.3 discount factor is outside the band
    assert curve[FAR] == pytest.approx(-(np.log(0.94) + np.log(0.92)) / 2 / t)


def test_american_fits_show_their_own_forward(views):
    row = views["xl_fits"].query("name == 'XLM2' and expiry == @FAR").iloc[0]
    assert (row.f_snap, row.df_snap, row.ccy) == (106.0, 0.93, "INR")
