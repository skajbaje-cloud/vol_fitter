"""The xl_* views on a real database, read as the SnM workbook reads them: rates, repos and the forwards they rebuild."""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.db.excel_contract import VIEWS, create_views, refresh_reference_tables
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.rates import CurveDef, CurvePoint, CurveSnap, SpreadMark

EARLY, LATE = datetime(2026, 12, 21, 23, 15), datetime(2026, 12, 24, 23, 15)
NEAR, FAR = date(2027, 3, 19), date(2028, 6, 16)
TENORS = (("1M", 30 / 365), ("1Y", 1.0), ("3Y", 3.0))
SPREAD = ((0.5, 0.002), (2.0, 0.005))
SPOT = 100.0
LEVEL, REPO, DIVS = 102.0, 0.003, ((date(2027, 3, 1), 1.5), (date(2027, 9, 1), 1.6), (date(2028, 3, 1), 1.7))    # XLC1's, contributed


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
           (("XLM1", "INR", "Asia/Kolkata"), ("XLM2", "INR", "Asia/Kolkata"), ("XLC1", "INR", "Asia/Kolkata"), ("XLG1", "INR", "Asia/Kolkata"), ("XLA1", "AUD", "Australia/Sydney"), ("XLA2", "AUD", "Australia/Sydney"))}
    for n, ts in ((n, ts) for n in ids for ts in (EARLY, LATE)):
        repo.upsert_snapshot(SnapshotRecord(ids[n], ts, spot=SPOT))
    near, far = (NEAR - LATE.date()).days / 365, (FAR - LATE.date()).days / 365
    df = np.exp(-0.047 * near)                                          # SOFR 4.5% and the 0.2% spread
    repo.save_carry_mark(CarryMark(ids["XLC1"], LATE, REPO, "lseg",
                                   tuple(MarkedDiv(d, a, "manual", None, None, True) for d, a in DIVS)))
    repo.upsert_maturity_params(pd.DataFrame([
        _fit(ids["XLC1"], EARLY, NEAR, 100.9, 0.99),
        _fit(ids["XLC1"], LATE, NEAR, 90.0, 1.1, "failed", ((LEVEL - 1.5) * np.exp((0.045 + REPO) * near), df)),
        _fit(ids["XLC1"], LATE, FAR, 90.0, 1.1, "ok", (103.5, np.exp(-0.05 * far))),
        _fit(ids["XLM1"], EARLY, NEAR, 101.0, 1.02), _fit(ids["XLM1"], LATE, NEAR, 101.5, 1.02), _fit(ids["XLM1"], LATE, FAR, 105.0, 0.5, "failed"),
        _fit(ids["XLM2"], LATE, NEAR, 90.0, 1.1, "failed", (100.8, 0.99)), _fit(ids["XLM2"], LATE, FAR, 90.0, 1.1, "ok", (106.0, 0.93)),
        _fit(ids["XLA1"], LATE, FAR, 104.0, 0.94), _fit(ids["XLA2"], LATE, FAR, 103.0, 0.92), _fit(ids["XLA2"], LATE, NEAR, 101.0, 1.3)]))
    # A coupled ETF stored at the close, on dividends contributed after it; its older surfaces, in the parent's units, stay out.
    for ts in (EARLY, LATE):
        repo.upsert_snapshot(SnapshotRecord(ids["XLG1"], ts, spot=52.0, status="coupled"))
    repo.save_carry_mark(CarryMark(ids["XLG1"], LATE + pd.Timedelta(days=1), REPO, "manual", (MarkedDiv(DIVS[0][0], 0.4, "manual", None, None, True),)))
    repo.upsert_maturity_params(pd.DataFrame([_fit(ids["XLG1"], EARLY, NEAR, 27000.0, 0.99),
                                              {**_fit(ids["XLG1"], LATE, NEAR, 90.0, 1.1, "ok", (52.1, 0.988)), "forward_source": "marked"}]))
    create_views(repo.engine)
    with repo.engine.connect() as conn:
        out = {k: pd.read_sql(text(f"SELECT * FROM {k}"), conn) for k in ("xl_fits", "xl_rates", "xl_repos", "xl_divs")}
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
    """cForwardModel.Forward at the anchor price: grown at rate less repo, less the dividends grown to the expiry."""
    fit = views["xl_fits"].query("name == @name and snapshot_ts == @ts").iloc[0]
    rates = _curve(views["xl_rates"], fit.ccy, ts.date())
    repos = views["xl_repos"].query("name == @name and as_of_ts == @ts").set_index("tenor").rate.astype(float).sort_index()
    grow = lambda d: np.exp((_at(rates, d) - _at(repos, d)) * (d - ts.date()).days / 365)
    divs = views["xl_divs"].query("name == @name and as_of_ts == @ts")
    return fit.anchor_px * grow(expiry) - sum(a * grow(expiry) / grow(d) for d, a in zip(divs.ex_date, divs.amount) if ts.date() < d <= expiry)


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


def test_contributed_dividends_come_with_net_repos(views):
    assert views["xl_divs"].query("name == 'XLC1'").groupby("as_of_ts").size().to_dict() == {LATE: 3}   # none before the contribution
    assert set(views["xl_divs"].query("as_of_ts == @LATE").name) == {"XLC1"}
    for expiry, forward in ((NEAR, (LEVEL - 1.5) * np.exp((0.045 + REPO) * (NEAR - LATE.date()).days / 365)), (FAR, 103.5)):
        assert _forward(views, "XLC1", LATE, expiry) == pytest.approx(forward, rel=2e-4)
    assert _forward(views, "XLC1", EARLY, NEAR) == pytest.approx(100.9, abs=1e-7)                       # and before it, as any other name


def test_american_fits_anchor_on_the_level_their_options_imply(views):
    px = views["xl_fits"].query("name == 'XLC1'").groupby("snapshot_ts").anchor_px.first()
    assert px[EARLY] == SPOT and px[LATE] == pytest.approx(LEVEL, rel=2e-4)                             # not the lagging spot of 100


def test_a_coupled_etf_gives_its_marked_forward(views):
    rows = views["xl_fits"].query("name == 'XLG1'")
    assert rows.snapshot_ts.tolist() == [LATE] and (rows.anchor_px.iloc[0], rows.f_snap.iloc[0], rows.df_snap.iloc[0]) == (52.0, 52.1, 0.988)
    assert _forward(views, "XLG1", LATE, NEAR) == pytest.approx(52.1, abs=1e-7)
