"""The force_european flag end to end: off, a name with American options is fitted on American forwards and vols; on,
every fit is what it was."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from vol_fitter.american.models import AmericanError
from vol_fitter.american.tree import ExpiryTree
from vol_fitter.american.vols import AmericanVols
from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.div_repo.source import fit_source
from vol_fitter.etf.parent import load_parent
from vol_fitter.orchestration.fit_run import run_fit, run_fit_job
from vol_fitter.orchestration.spline_run import run_spline_study
from vol_fitter.pricing.black76_pricer import Black76Pricer
from vol_fitter.pricing.business_time import year_fraction
from vol_fitter.pricing.forward_fitter import ForwardFitter
from vol_fitter.rates import CurveDef, CurvePoint, CurveSnap, SpreadMark
from vol_fitter.rates.market import snap_rates
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

NY = "America/New_York"
OLD, TS, NEXT = datetime(2026, 12, 23, 1, 15), datetime(2026, 12, 25, 1, 15), datetime(2026, 12, 26, 1, 15)
EXPIRIES = (date(2027, 1, 15), date(2027, 2, 19), date(2027, 12, 17))
CURVE = (CurvePoint("1M", date(2027, 1, 24), 31 / 365, 4.3, 0.0425), CurvePoint("5Y", date(2031, 12, 24), 5.0, 4.6, 0.0455))
DIVS = tuple(MarkedDiv(date(2027, m, 22), 0.8, "manual", None, None, True) for m in (3, 6, 9))
LEVEL, REPO, VOL = 676.0, 0.0045, 0.21


def _price(view, ts, level) -> tuple[pd.DataFrame, dict[date, float]]:
    """American quotes at a flat vol, from the dividends and repo above."""
    rows, forward = [], {}
    t0 = view.t0
    for e, T in zip(EXPIRIES, year_fraction(ts.date(), list(EXPIRIES), NY)):
        tau, life = view.clock.tau(e, t0), (e - t0).days / 365
        z = view.z(e)
        live = [d for d in DIVS if d.ex_date <= e]
        pv = [d.amount * np.exp(-(view.z(d.ex_date) + REPO) * view.clock.tau(d.ex_date, t0)) for d in live]
        tree = ExpiryTree(level, life, (z + view.d(e)) * tau / life, (z + REPO) * tau / life, [(d.ex_date - t0).days / 365 for d in live], pv)
        forward[e] = float(tree.forward)
        K = np.arange(560.0, 801.0, 20.0)
        for is_call in (True, False):
            mid = AmericanVols(tree).price(K, np.full(len(K), VOL * np.sqrt(T / life)), np.full(len(K), is_call))
            h = np.minimum(0.05 + 0.002 * mid, 0.4 * mid)
            rows += [dict(expiry_date=e, T=float(T), strike=k, is_call=is_call, bid=m - w, ask=m + w,
                          instrument=f"AM{e:%y%m%d}{k:.0f}{'CP'[not is_call]}") for k, m, w in zip(K, mid, h)]
    return pd.DataFrame(rows), forward


@pytest.fixture(scope="module")
def am(repo):
    curve_id = repo.save_rate_curve(CurveDef("XAM", "TEST", "A{tenor}=", ("1M", "5Y")))
    for d in (22, 24):
        repo.save_rate_snap(curve_id, CurveSnap(datetime(2026, 12, d, 6, 0), date(2026, 12, d - 1), "daily", "ok", CURVE, origin="backfill"))
    repo.save_spread_mark(SpreadMark("XAM", "OCC", datetime(2026, 12, 1), ((1.0, 0.0043),)))
    nid = repo.get_or_create_name_id(NameRecord(name="AMR.O", chain_ric="0#AMR*.U", currency="XAM", timezone=NY))
    truth = {}
    for ts, level in ((OLD, LEVEL), (TS, LEVEL), (NEXT, LEVEL + 9)):
        q, truth[ts] = _price(snap_rates(repo, "XAM", ts).view, ts, level)
        fwds = ForwardFitter().fit_all(q)
        q = Black76Pricer().price_quotes(q, fwds)
        repo.upsert_snapshot(SnapshotRecord(nid, ts, spot=level - 1.5))                     # a lagging spot changes nothing
        repo.upsert_maturity_params(pd.DataFrame([dict(name_id=nid, snapshot_ts=ts, expiry_date=f.expiry_date, T=f.T, forward=f.forward,
                                                       discount_factor=f.discount_factor) for f in fwds]))
        repo.insert_quotes(q.drop(columns=["forward", "discount_factor"]).assign(name_id=nid, snapshot_ts=ts))
    repo.save_carry_mark(CarryMark(nid, TS, 1, 1, LEVEL, REPO, "lseg", DIVS))
    return nid, truth


def _fitted(repo, nid, ts) -> pd.DataFrame:
    return repo.fetch_maturity_params(nid, ts).sort_values("expiry_date").reset_index(drop=True)


def test_which_pricer_a_name_uses(repo, am):
    rec = repo.get_name("AMR.O")
    assert rec.force_european and fit_source(rec) == "implied"                              # never set: as before
    assert fit_source(replace(rec, exercise_style="A")) == "implied" and fit_source(replace(rec, forward_source="div_repo")) == "div_repo"
    off = replace(rec, force_european=False)
    assert fit_source(replace(off, exercise_style="A")) == "american"
    assert fit_source(replace(off, exercise_style="E")) == "implied" and fit_source(replace(off, exercise_style="E", forward_source="div_repo")) == "div_repo"
    with pytest.raises(AmericanError, match="Snapshot it once"):
        fit_source(off)


def test_a_fit_with_the_flag_on_and_then_off(repo, am):
    nid, truth = am
    quotes, stored = repo.fetch_quotes(nid, TS), _fitted(repo, nid, TS)
    run_fit(repo, "AMR.O", TS)
    eu = _fitted(repo, nid, TS)
    assert eu["forward_source"].isna().all() and eu["fit_forward"].isna().all()

    repo.set_exercise_style(nid, "A")
    repo.update_name("AMR.O", force_european=False)
    assert all(e.status == "ok" for e in run_fit(repo, "AMR.O", TS).expiries)
    us = _fitted(repo, nid, TS)
    assert (us["forward_source"] == "american").all()
    assert us["fit_forward"].to_numpy() == pytest.approx([truth[TS][e] for e in EXPIRIES], rel=2e-5)
    assert us["sigma_atm"].to_numpy() == pytest.approx([VOL] * 3, abs=2e-4) and np.abs(us["skew"]).max() < 1e-3
    assert abs(eu["forward"].iloc[2] - truth[TS][EXPIRIES[2]]) > 3                          # what the switch is for
    pd.testing.assert_frame_equal(repo.fetch_quotes(nid, TS), quotes)                       # as snapped
    pd.testing.assert_frame_equal(us[["forward", "discount_factor"]], stored[["forward", "discount_factor"]])

    parent = load_parent(repo, "AMR.O", TS)
    assert [f.forward for f in parent.fits] == us["fit_forward"].tolist()[:len(parent.fits)]
    study = run_spline_study(repo, repo.get_name("AMR.O"), TS)
    assert [e.forward for e in study] == pytest.approx(us["fit_forward"].tolist())

    repo.update_name("AMR.O", force_european=True)
    run_fit(repo, "AMR.O", TS)
    pd.testing.assert_frame_equal(_fitted(repo, nid, TS).drop(columns="fit_ts"), eu.drop(columns="fit_ts"))     # and back


def test_what_is_missing_stops_the_fit(repo, am, monkeypatch):
    nid, _ = am
    repo.set_exercise_style(nid, "A")
    repo.update_name("AMR.O", force_european=False)
    before = _fitted(repo, nid, OLD)
    with pytest.raises(AmericanError, match="Contribute them on the Dividends tab"):
        run_fit(repo, "AMR.O", OLD)
    pd.testing.assert_frame_equal(_fitted(repo, nid, OLD), before)
    got = run_fit_job(repo, "AMR.O", "all")                                                 # one old snapshot doesn't stop the rest
    assert [r.snapshot_ts for r in got] == [TS, NEXT]
    repo.update_name("AMR.O", currency="XNO")
    with pytest.raises(AmericanError, match="No XNO rate curve"):
        run_fit_job(repo, "AMR.O", "all")
    repo.update_name("AMR.O", currency=None)
    with pytest.raises(AmericanError, match="needs a currency"):
        run_fit(repo, "AMR.O", TS)
    repo.update_name("AMR.O", currency="XAM")
    monkeypatch.setattr(repo, "spread_in_force", lambda *a: None)
    with pytest.raises(AmericanError, match="discounting spread"):
        run_fit(repo, "AMR.O", TS)


def test_over_http(repo, am, tmp_path):
    nid, truth = am
    repo.set_exercise_style(nid, "A")
    app = create_app(frontend_dist=tmp_path)
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        assert c.patch("/api/names/AMR.O", json={"force_european": False}).json()["force_european"] is False
        run_fit(repo, "AMR.O", TS)
        ask = lambda ts, **kw: c.get("/api/smile", params={"name": "AMR.O", "snapshot_ts": ts.isoformat(), "expiry": "2027-12-17", **kw})
        s = ask(TS).json()
        assert s["forward_source"] == "american" and s["params"]["forward"] == pytest.approx(truth[TS][EXPIRIES[2]], rel=2e-5)
        mid = [(a + b) / 2 for a, b in zip(s["quotes"]["bid_iv"], s["quotes"]["ask_iv"]) if a and b]
        assert mid == pytest.approx([VOL] * len(mid), abs=2e-3) and s["implied_forward"] < s["params"]["forward"] - 3
        assert ask(TS, forward="implied").json()["forward_source"] == "implied"
        assert ask(OLD).json()["forward_source"] == "implied"                               # nothing to price it on: shown as snapped
        assert ask(OLD, forward="american").status_code == 400
        assert c.patch("/api/names/AMR.O", json={"force_european": True}).json()["force_european"] is True
        assert ask(TS).json()["forward_source"] == "american"                               # a fit opens on what it was made on
