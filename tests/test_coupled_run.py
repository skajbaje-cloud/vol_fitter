"""A coupled ETF end to end on the `<db>_test` database: what a run starts from, what holds it, and what it stores.

The parent's fit is made up (its forwards are nonsense on purpose: a run must not use them). Stamps are this machine's
clock, as snapshots' are.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from vol_fitter import config
from vol_fitter.carry.marked import marked_carry
from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.coupling import CouplingConfig, marginal_from_smile, nig
from vol_fitter.coupling.models import CouplingError
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.etf.grid import ONE_MONTH
from vol_fitter.orchestration import closes_run, coupled_inputs as inputs_module
from vol_fitter.orchestration.closes_run import last_closed_session, run_closes
from vol_fitter.orchestration.coupled_inputs import coupled_inputs
from vol_fitter.orchestration.coupled_run import _chain, month_shape, run_coupled, run_coupled_job
from vol_fitter.orchestration.fit_run import run_fit_job
from vol_fitter.pricing.business_time import year_fraction
from vol_fitter.rates import CurveDef, CurvePoint, CurveSnap, SpreadMark
from vol_fitter.rates.settle import from_market
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

NY = "America/New_York"
ny = lambda *a: from_market(datetime(*a), NY)
CLOSE = date(2026, 12, 30)                                   # a Wednesday
EARLIER, PARENT_TS = ny(2026, 12, 22, 15, 15), ny(2026, 12, 30, 15, 15)
MONTHLIES = [date(2027, 1, 15), date(2027, 2, 19), date(2027, 3, 19), date(2027, 4, 16), date(2027, 5, 21), date(2027, 6, 17), date(2027, 7, 16)]
QQQ, FUND = 680.0, 52.0
CURVE = (CurvePoint("1M", date(2027, 1, 29), 30 / 365, 4.0, 0.040), CurvePoint("5Y", date(2031, 12, 30), 5.0, 4.4, 0.043))
manual = lambda *divs: tuple(MarkedDiv(d, a, "manual", None, None, True) for d, a in divs)
SCRIPT = '''"""Test fund."""
from datetime import date
from vol_fitter.etf.strategy import Call, CoveredCall


class Fund(CoveredCall):
    book_date = date({book_date})
    calls = [Call(-0.05, 660.0, date(2027, 1, 8)), Call(-0.05, 690.0, date(2027, 1, 22)), Call(-0.05, 600.0, date(2026, 12, 24))]
    sell, every = 0.05, "{every}"
    fee = 0.0029
    n_paths = 8_000
'''


def _parent_rows(nid: int, ts: datetime, atm: float) -> pd.DataFrame:
    """Every monthly fitted, the near ones marked failed because their quotes are tighter than the smile can follow."""
    rows = [dict(name_id=nid, snapshot_ts=ts, expiry_date=e, T=9.0, forward=1.0, discount_factor=0.1, fit_forward=2.0,
                 fit_discount_factor=0.2, forward_source="american", sigma_atm=atm + 0.002 * i, skew=0.05, kappa_put=0.03,
                 kappa_call=0.01, smile_w=0.7, fit_status="failed" if i < 5 else "ok", smile_quality_flag="failed" if i < 5 else "ok",
                 pct_inside=0.2 if i < 5 else 0.8) for i, e in enumerate(MONTHLIES)]
    return pd.DataFrame(rows + [{**rows[0], "expiry_date": date(2027, 1, 8), "sigma_atm": 0.9}])      # a weekly: not read


def _save_parent_quotes(repo, nid: int, ts: datetime, expiry: date, miss: float) -> None:
    """Two quotes `miss` from the smile and a penny put ten vol points from it, spreads tighter than the fit's floor."""
    q = pd.DataFrame([dict(name_id=nid, snapshot_ts=ts, instrument=f"P{expiry:%y%m%d}{k}", expiry_date=expiry, delta=d, u=m / 0.0025)
                      for k, d, m in ((600, 0.7, miss), (700, 0.3, -miss), (400, 0.99, -0.1))])
    repo.insert_quotes(q.drop(columns=["delta", "u"]).assign(is_call=False, bid_iv=0.1995, ask_iv=0.2005))
    repo.upsert_fit_quotes(q.assign(excluded=False))


@pytest.fixture(scope="module")
def fund(repo):
    curve_id = repo.save_rate_curve(CurveDef("XCP", "TEST", "C{tenor}=", ("1M", "5Y")))
    repo.save_rate_snap(curve_id, CurveSnap(ny(2026, 12, 30, 15, 15), CLOSE, "live", "ok", CURVE))
    repo.save_spread_mark(SpreadMark("XCP", "OCC", ny(2026, 12, 28, 9, 0), ((1.0, 0.0043),)))
    parent = repo.get_or_create_name_id(NameRecord(name="CPQ.O", chain_ric="0#CPQ*.U", currency="XCP", timezone=NY))
    kid = repo.get_or_create_name_id(NameRecord(name="CPG.O", chain_ric="0#CPG*.U", currency="XCP", timezone=NY, parent_name="CPQ.O"))
    for ts, atm in ((EARLIER, 0.25), (PARENT_TS, 0.18)):
        repo.upsert_snapshot(SnapshotRecord(parent, ts, spot=611.0))                       # a lagging spot changes nothing
        repo.upsert_maturity_params(_parent_rows(parent, ts, atm))
        for e in MONTHLIES:
            _save_parent_quotes(repo, parent, ts, e, 0.0075)
    repo.save_closes(parent, {CLOSE: QQQ, date(2026, 12, 29): 675.0, date(2026, 12, 31): 683.0})
    repo.save_closes(kid, {CLOSE: FUND, date(2026, 12, 29): 51.8})
    repo.save_carry_mark(CarryMark(parent, PARENT_TS, 0.0045, "manual", manual((date(2027, 3, 22), 0.8), (date(2027, 6, 21), 0.8))))
    repo.save_carry_mark(CarryMark(kid, ny(2026, 12, 31, 10, 15), 0.001, "manual",         # entered after the close: still the one used
                                   manual(*((date(2027, m, 4), 0.42) for m in (1, 2, 3, 5, 6)), (date(2027, 4, 5), 0.0))))
    return kid, parent


@pytest.fixture()
def script(tmp_path, monkeypatch):
    """Write the fund's script; the clock stands at 9:00 on 31 December in New York."""
    monkeypatch.setattr(config, "STRATEGY_DIR", tmp_path / "strategies")
    monkeypatch.setattr(config, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(inputs_module, "market_today", lambda tz: date(2026, 12, 31))
    monkeypatch.setattr(inputs_module, "last_closed_session", lambda tz: last_closed_session(tz, ny(2026, 12, 31, 9, 0)))
    (tmp_path / "strategies").mkdir()

    def write(book_date="2026, 12, 30", every="week", source=SCRIPT):
        (tmp_path / "strategies" / "CPG_O.py").write_text(source.format(book_date=book_date, every=every))
    write()
    return write


def test_what_a_run_starts_from(repo, fund, script):
    x = coupled_inputs(repo, repo.get_name("CPG.O"))
    assert x.holds == [] and x.notes == []
    assert (x.close_date, x.fund_close, x.parent_close) == (CLOSE, FUND, QQQ)              # the 31st has the parent's only
    assert x.parent_ts == PARENT_TS and x.surface == MONTHLIES[:6]
    assert x.trades[:2] == [date(2026, 12, 31), date(2027, 1, 8)]                           # New Year's Day is a Friday
    assert date(2027, 1, 4) in x.nodes and date(2027, 4, 5) not in x.nodes                  # a dividend, and one struck out
    assert [f.expiry for f in x.fits] == MONTHLIES
    assert [f.params[0] for f in x.fits] == pytest.approx([0.18 + 0.002 * i for i in range(7)])
    assert [f.T for f in x.fits] == pytest.approx(year_fraction(CLOSE, MONTHLIES, NY).tolist())
    carry = marked_carry(repo, repo.get_name("CPQ.O"), CLOSE, QQQ)
    assert [f.forward for f in x.fits] == pytest.approx([carry.forward(e) for e in MONTHLIES])


def test_forwards_from_dividends_and_repo(repo, fund):
    carry = marked_carry(repo, repo.get_name("CPQ.O"), CLOSE, QQQ)
    view, clock = carry.view, carry.view.clock
    e, ex = date(2027, 4, 16), date(2027, 3, 22)
    G = lambda d: np.exp((view.z(d) + 0.0045) * clock.tau(d, CLOSE))
    assert carry.asof == CLOSE and carry.forward(CLOSE) == QQQ and carry.discount(CLOSE) == 1.0
    assert carry.forward(date(2027, 3, 19)) == pytest.approx(QQQ * G(date(2027, 3, 19)))
    assert carry.forward(e) == pytest.approx(G(e) * (QQQ - 0.8 / G(ex)))
    assert carry.discount(e) == pytest.approx(np.exp(-(view.z(e) + 0.0043) * clock.tau(e, CLOSE)))
    assert np.exp(carry.div_index(e)) * carry.forward(e) == pytest.approx(QQQ * G(e))       # dividends reinvested
    assert carry.at_spot(700.0).forward(ex) == pytest.approx(G(ex) * 700.0 - 0.8)


def test_what_holds_a_run(repo, fund, script):
    kid, parent = fund
    holds = lambda **k: coupled_inputs(repo, repo.get_name("CPG.O"), **k).holds
    script("2026, 12, 18")
    assert "missing the sale of 2026-12-24" in holds()[0]
    with pytest.raises(CouplingError, match="on hold: missing the sale of 2026-12-24"):
        run_coupled(repo, "CPG.O")
    script(source="from vol_fitter.etf.strategy import CoveredCall\n\n\nclass Fund(CoveredCall):\n    sell = 0.05\n")
    assert len(holds()) == 1 and "set book_date" in holds()[0]
    script(source=SCRIPT + "    def trade(self, book):\n        return 1 / 0\n")
    assert holds() == ["ZeroDivisionError: division by zero"]
    script()
    assert holds(parent_ts=ny(2026, 12, 1, 15, 15)) == [f"CPQ.O has no fit at {ny(2026, 12, 1, 15, 15)}"]


@pytest.mark.parametrize("change, message", [
    ({"smile_quality_flag": "unsolved"}, "2027-02-19 didn't converge"),
    ({"pct_inside": 0.7}, "2027-02-19 didn't converge"),                    # failed with 70% inside: only the optimizer can have done it
    ({"fit_status": None}, "2027-02-19 isn't fitted"),
])
def test_a_parent_expiry_that_cannot_be_used(repo, fund, script, change, message):
    _, parent = fund
    rows = _parent_rows(parent, PARENT_TS, 0.18).iloc[[1]]
    try:
        repo.upsert_maturity_params(rows.assign(**change))
        x = coupled_inputs(repo, repo.get_name("CPG.O"))
        assert x.holds == [f"needs 6 monthlies in a row from CPQ.O's fit and has 1: {message}"]
    finally:
        repo.upsert_maturity_params(rows)


def test_a_parent_smile_is_judged_between_5_and_95_delta(repo, fund, script):
    _, parent = fund
    x = coupled_inputs(repo, repo.get_name("CPG.O"))
    assert x.holds == [] and [m.miss for m in x.months] == pytest.approx([0.0075] * 7)      # the penny put doesn't count
    try:
        _save_parent_quotes(repo, parent, PARENT_TS, MONTHLIES[1], 0.0121)
        x = coupled_inputs(repo, repo.get_name("CPG.O"))
        assert x.holds == ["needs 6 monthlies in a row from CPQ.O's fit and has 1: 2027-02-19 misses its quotes by 1.21 vol points"]
    finally:
        _save_parent_quotes(repo, parent, PARENT_TS, MONTHLIES[1], 0.0075)


def test_every_month_has_the_shape_of_the_smile_one_month_out(repo, fund, script):
    x, cfg = coupled_inputs(repo, repo.get_name("CPG.O")), CouplingConfig(n_paths=2_000)
    shape_at_a_month = lambda p: nig.fit_nig(marginal_from_smile(p, ONE_MONTH, 1.0, 0.7), cfg)[0]
    jan, feb = (replace(f, params=p) for f, p in zip(x.fits, ((0.18, 0.05, 0.00, 0.03), (0.18, 0.04, 0.04, 0.01))))
    b = (ONE_MONTH - jan.T) / (feb.T - jan.T)
    assert 0 < b < 1
    x.fits[:2] = jan, feb
    between = month_shape(x, cfg)
    want = shape_at_a_month((0.18, *((1 - b) * p + b * q for p, q in zip(jan.params[1:], feb.params[1:]))))
    assert (between.s, between.kappa) == pytest.approx((want.s, want.kappa), rel=1e-3)
    x.fits = x.fits[1:]                                                                     # none before it: the first one's
    alone, want = month_shape(x, cfg), shape_at_a_month(feb.params)
    assert (alone.s, alone.kappa) == pytest.approx((want.s, want.kappa), rel=1e-3)
    assert abs(alone.b / alone.a) < abs(between.b / between.a) - 0.05

    monthly = [marginal_from_smile(f.params, f.T, f.forward, f.w, f.expiry, cfg) for f in x.fits[:2]]
    assert [_chain(x, monthly, s, cfg).shape for s in (between, alone, between)] == [between, alone, between]     # cached apart


def test_the_first_month_can_be_dropped(repo, fund, script):
    _, parent = fund
    drop, january = SCRIPT + "    drop_first_month = True\n", _parent_rows(parent, PARENT_TS, 0.18).iloc[[0]]
    try:
        repo.upsert_maturity_params(january.assign(smile_quality_flag="unsolved", kappa_put=-0.05))
        assert coupled_inputs(repo, repo.get_name("CPG.O")).holds == ["needs 6 monthlies in a row from CPQ.O's fit and has 0: 2027-01-15 didn't converge"]
        script(source=drop, every="month")
        x = coupled_inputs(repo, repo.get_name("CPG.O"))
        assert x.holds == [] and x.notes[0].startswith("2027-01-15 is left out")
        assert x.surface == MONTHLIES[1:6] == [f.expiry for f in x.fits]
        assert date(2027, 1, 8) in x.nodes                                                  # a call still expires before the first one
        got = run_coupled(repo, "CPG.O", write=False).expiries
        assert [e.expiry_date for e in got] == MONTHLIES[1:6] and all(0.12 < e.params[0] < 0.195 for e in got)
    finally:
        repo.upsert_maturity_params(january)
    script(source=drop + "    surface_expiries = 1\n")
    assert "leaves no expiry once the first month is dropped" in coupled_inputs(repo, repo.get_name("CPG.O")).holds[0]


def test_a_run_lands_on_the_funds_own_snapshot(repo, fund, script):
    kid, _ = fund
    script(every="month")                                                                   # fewer sales: a quicker run
    own = [ny(2026, 12, 30, 10, 15), ny(2026, 12, 30, 15, 15), ny(2026, 12, 31, 10, 15)]
    quotes = pd.DataFrame([dict(name_id=kid, instrument=f"G{k:.0f}", strike=k, expiry_date=MONTHLIES[0], T=11 / 252, is_call=True, bid=b, ask=b + 0.2)
                           for k, b in ((50.0, 2.1), (52.0, 0.8), (54.0, 0.2))])
    for ts in own:
        repo.upsert_snapshot(SnapshotRecord(kid, ts, spot=51.9))
        repo.insert_quotes(quotes.assign(snapshot_ts=ts))
        repo.upsert_maturity_params(pd.DataFrame([dict(name_id=kid, snapshot_ts=ts, expiry_date=MONTHLIES[0], T=11 / 252, forward=51.7, discount_factor=0.99)]))
    assert run_coupled(repo, "CPG.O", write=False).snapshot_ts == own[1]
    assert repo.fetch_maturity_params(kid, own[1])["fit_status"].isna().all()               # a preview stores nothing

    r = run_coupled(repo, "CPG.O")
    assert r.snapshot_ts == own[1]                                                          # the newest of the close's day, New York's
    rows = repo.fetch_maturity_params(kid, own[1]).sort_values("expiry_date")
    assert rows["expiry_date"].tolist() == MONTHLIES[:6] and (rows["forward_source"] == "marked").all()
    carry = marked_carry(repo, repo.get_name("CPG.O"), CLOSE, 51.9)                         # at the snapshot's spot, as its quotes
    assert rows["fit_forward"].tolist() == pytest.approx([carry.forward(e) for e in MONTHLIES[:6]])
    assert (rows["forward"].iloc[0], rows["discount_factor"].iloc[0]) == (51.7, 0.99)       # as snapped
    assert rows["T"].tolist() == pytest.approx(year_fraction(CLOSE, MONTHLIES[:6], NY).tolist())
    assert rows["sigma_atm"].between(0.12, 0.185).all()                                     # sold calls: below the parent's
    assert repo.fetch_maturity_params(kid, own[2])["fit_status"].isna().all()
    assert run_fit_job(repo, "CPG.O", "unfitted") == []

    app = create_app(runners={"fit": lambda p: []}, frontend_dist=config.OUT_DIR / "none")
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as client:
        s = client.get("/api/smile", params={"name": "CPG.O", "snapshot_ts": own[1].isoformat(), "expiry": str(MONTHLIES[0])}).json()
        assert s["forward_source"] == "marked" and s["params"]["forward"] == pytest.approx(carry.forward(MONTHLIES[0]))
        assert s["implied_forward"] == 51.7 and all(v is not None for v in s["quotes"]["ask_iv"])
        listed = next(c for c in client.get("/api/coupled").json() if c["name"] == "CPG.O")
        assert listed["holds"] == [] and [c["live"] for c in listed["calls"]] == [True, True, False]
        assert listed["next_sale"] == "2027-01-15" and [m["used"] for m in listed["months"]] == [True] * 6 + [False]
        assert listed["parent_fits"] == [PARENT_TS.isoformat(), EARLIER.isoformat()]
        assert {r["run"] for r in listed["runs"]} == {f"20261230_{PARENT_TS:%Y%m%d_%H%M%S}{p}" for p in ("", "_preview")}
        got = client.get(f"/api/coupled/CPG.O/runs/20261230_{PARENT_TS:%Y%m%d_%H%M%S}").json()
        assert got["close_date"] == str(CLOSE) and (got["spot"], got["price"]) == (QQQ, FUND)
        assert [round(p["cash"], 6) for p in got["payouts"]] == [0.42] * 5
        assert all(abs(e["forward_check"]) < 0.002 for e in got["expiries"])


def test_the_parent_fit_asked_for_is_used_from_the_same_close(repo, fund, script):
    script(every="month")
    old = run_coupled(repo, "CPG.O", EARLIER, write=False)
    new = run_coupled_job(repo, "CPG.O", "preview", PARENT_TS.isoformat())[0]
    assert old.expiries[0].params[0] > new.expiries[0].params[0] + 0.05                    # 25% against 18% at the money
    doc = json.loads((config.OUT_DIR / "coupled" / "CPG_O" / f"20261230_{EARLIER:%Y%m%d_%H%M%S}_preview" / "surface.json").read_text())
    assert doc["spot"] == QQQ and doc["expiries"][0]["marked_forward"] == pytest.approx(marked_carry(repo, repo.get_name("CPG.O"), CLOSE, FUND).forward(MONTHLIES[0]))


def test_a_fund_that_sells_nothing_keeps_the_parents_smile(repo, fund, script):
    script(source="""from datetime import date
from vol_fitter.etf.strategy import Strategy


class Fund(Strategy):
    book_date, n_paths = date(2026, 12, 30), 40_000
""")
    got = run_coupled(repo, "CPG.O", write=False).expiries
    assert [e.params[0] for e in got] == pytest.approx([0.18 + 0.002 * i for i in range(6)], abs=0.006)      # the paths' own miss, and noise


def test_with_no_snapshot_that_day_it_is_stored_at_the_close(repo, fund, script, monkeypatch):
    _, parent = fund
    kid = repo.get_or_create_name_id(NameRecord(name="CPN.O", chain_ric="0#CPN*.U", currency="XCP", timezone=NY, parent_name="CPQ.O"))
    script(every="month")
    (config.STRATEGY_DIR / "CPN_O.py").write_text((config.STRATEGY_DIR / "CPG_O.py").read_text())
    x = coupled_inputs(repo, repo.get_name("CPN.O"))
    assert "no day has a stored close for both" in x.holds[0]
    repo.save_closes(kid, {date(2026, 12, 29): 20.0})
    x = coupled_inputs(repo, repo.get_name("CPN.O"))
    assert x.close_date == date(2026, 12, 29) and "the 2026-12-30 close is out" in x.notes[0]
    repo.save_closes(kid, {CLOSE: 20.5})
    assert coupled_inputs(repo, repo.get_name("CPN.O")).holds == ["no dividends and repo are contributed for CPN.O: contribute them on the Dividends tab"]
    repo.save_carry_mark(CarryMark(kid, ny(2026, 12, 31, 0, 0), 0.0, "manual", ()))
    at = run_coupled(repo, "CPN.O").snapshot_ts
    assert at == ny(2026, 12, 30, 16, 0) and repo.fetch_snapshot(kid, at)["spot"] == 20.5
    rows = repo.fetch_maturity_params(kid, at)
    assert repo.fetch_snapshot(kid, at)["status"] == "coupled" and (rows["forward"] == rows["fit_forward"]).all()
    assert run_coupled(repo, "CPN.O").snapshot_ts == at                                     # again: the same place


def test_a_stored_run_replaces_the_whole_surface(repo, fund, script):
    kid = repo.get_or_create_name_id(NameRecord(name="CPR.O", chain_ric="0#CPR*.U", currency="XCP", timezone=NY, parent_name="CPQ.O"))
    repo.save_closes(kid, {CLOSE: FUND})
    repo.save_carry_mark(CarryMark(kid, ny(2026, 12, 31, 0, 0), 0.0, "manual", ()))

    def run(drop: bool, write: bool = True):
        script(every="month", source=SCRIPT + f"    drop_first_month = {drop}\n")
        (config.STRATEGY_DIR / "CPR_O.py").write_text((config.STRATEGY_DIR / "CPG_O.py").read_text())
        ts = run_coupled(repo, "CPR.O", write=write).snapshot_ts
        return ts, repo.fetch_maturity_params(kid, ts).sort_values("expiry_date").set_index("expiry_date")

    at_close, rows = run(drop=False)                                                        # no snapshot that day: at the close
    assert rows.index.tolist() == MONTHLIES[:6]
    assert run(drop=True, write=False)[1].equals(rows)                                      # a preview leaves the stored one alone
    _, rows = run(drop=True)
    assert rows.index.tolist() == MONTHLIES[1:6] and rows["fit_ts"].nunique() == 1          # January was the run's own: gone

    own = ny(2026, 12, 30, 10, 15)                                                          # a snapshot fitted to its quotes before
    january = dict(name_id=kid, snapshot_ts=own, instrument="R50", expiry_date=MONTHLIES[0])
    repo.upsert_snapshot(SnapshotRecord(kid, own, spot=51.9))
    repo.insert_quotes(pd.DataFrame([dict(january, strike=50.0, T=11 / 252, is_call=True, bid=2.1, ask=2.3)]))
    repo.upsert_fit_quotes(pd.DataFrame([dict(january, delta=0.7, u=0.5, excluded=False)]))
    repo.upsert_maturity_params(pd.DataFrame([dict(name_id=kid, snapshot_ts=own, expiry_date=MONTHLIES[0], T=11 / 252, forward=51.7, discount_factor=0.99,
                                                   sigma_atm=0.3, fit_status="ok", fit_method="joint", pct_inside=0.4, n_fit_quotes=1, n_outliers=3, fit_objective=9.0)]))
    quote_fit = ["pct_inside", "n_fit_quotes", "n_outliers", "fit_objective"]
    ts, rows = run(drop=False)
    assert ts == own and rows.index.tolist() == MONTHLIES[:6] and (rows["fit_method"] == "coupled").all()
    assert rows[quote_fit].isna().all(axis=None) and repo.fetch_fit_quotes(kid, own).empty
    _, rows = run(drop=True)
    assert rows.index.tolist() == MONTHLIES[:6] and rows["fit_ts"].nunique() == 1           # January was snapped: it stays, unfitted
    fitted = [c for c in rows.columns if c not in ("id", "name_id", "snapshot_ts", "T", "forward", "discount_factor")]
    assert rows.loc[MONTHLIES[0], fitted].isna().all() and rows.loc[MONTHLIES[1:6], "fit_status"].eq("ok").all()
    assert rows.loc[MONTHLIES[0], ["forward", "discount_factor"]].tolist() == [51.7, 0.99] and len(repo.fetch_quotes(kid, own)) == 1
    assert repo.fetch_maturity_params(kid, at_close)["expiry_date"].nunique() == 5          # another snapshot's surface: untouched

    with pytest.raises(IntegrityError):                                                     # a write that fails leaves the old one whole
        repo.replace_fit(kid, own, pd.DataFrame([dict(name_id=kid, snapshot_ts=own, expiry_date=None, sigma_atm=0.1)]))
    assert repo.fetch_maturity_params(kid, own).sort_values("expiry_date").set_index("expiry_date").equals(rows)
    app = create_app(runners={"fit": lambda p: []}, frontend_dist=config.OUT_DIR / "none")
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as client:
        smile = lambda e: client.get("/api/smile", params={"name": "CPR.O", "snapshot_ts": own.isoformat(), "expiry": str(e)})
        assert smile(MONTHLIES[0]).status_code == 200 and smile(MONTHLIES[0]).json()["params"]["fit_status"] is None
        assert smile(MONTHLIES[1]).json()["params"]["fit_status"] == "ok"


class FakeLseg:
    """Daily history as LSEG gives it: the first day in part, and a row for the day still trading."""
    def __init__(self, frame):
        self.frame = frame

    def history(self, rics, fields, start, end):
        self.asked = (rics, fields, start, end)
        return self.frame


def test_closes_are_fetched_for_funds_and_parents(repo, fund):
    days = pd.to_datetime(["2026-12-24", "2026-12-30", "2026-12-31"])
    lseg = FakeLseg(pd.DataFrame({"CPQ.O": [np.nan, 680.5, 684.0], "CPG.O": [51.5, 52.1, 52.3], "CPN.O": [np.nan, np.nan, 20.6]}, index=days))
    kept = repo.list_closes(fund[1])
    got = run_closes(repo, lseg, now=ny(2026, 12, 31, 16, 59))                              # that day's close isn't out yet
    assert {"CPQ.O", "CPG.O", "CPN.O"} <= set(lseg.asked[0]) and lseg.asked[1] == [config.CLOSE_FIELD]
    assert got.last_session == CLOSE and "CPN.O" in got.missing and "CPG.O" not in got.missing
    assert repo.list_closes(fund[0])[CLOSE] == 52.1 and date(2026, 12, 31) not in repo.list_closes(fund[0])
    run_closes(repo, lseg, now=ny(2026, 12, 31, 17, 0))
    assert repo.list_closes(fund[0])[date(2026, 12, 31)] == 52.3 and repo.list_closes(fund[1])[date(2026, 12, 31)] == 684.0
    with pytest.raises(ValueError, match="no closing prices"):
        run_closes(repo, FakeLseg(pd.DataFrame()), now=ny(2026, 12, 31, 17, 0))
    repo.save_closes(fund[1], kept)


def test_the_last_session_whose_close_is_out():
    assert last_closed_session(NY, ny(2026, 12, 28, 9, 0)) == date(2026, 12, 24)            # Monday morning after Christmas
    assert last_closed_session(NY, ny(2027, 1, 1, 18, 0)) == date(2026, 12, 31)
    assert closes_run.closes_of(pd.DataFrame({config.CLOSE_FIELD: [1.5]}, index=[pd.Timestamp("2026-12-30")]), "X.O", CLOSE) == {CLOSE: 1.5}
