"""Div repo: the forward it builds, versions in force on a date, repricing quotes on it, and its HTTP routes.

Database tests run on the `<db>_test` database; names are prefixed DR.
"""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.div_repo import Curve, Div, DivRepo, DivRepoError
from vol_fitter.div_repo.source import load_div_repo, on_forward, reprice
from vol_fitter.pricing.black76_pricer import Black76Pricer
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

ASOF = date(2027, 1, 4)
TS = datetime(2027, 1, 4, 15, 0, 0)
EXP = date(2028, 1, 4)                      # 365 days on: tau = 1


def _dr(divs=()) -> DivRepo:
    return DivRepo(ASOF, "USD", Curve((0.5, 2.0), (0.04, 0.04)), Curve.of([{"tenor_years": 1.0, "rate": 0.005}]),
                   tuple(divs))


def test_forward_and_discount_factor():
    half = date(2027, 7, 5)                 # 182 days
    dr = _dr([Div(half, 1.0), Div(date(2027, 1, 4), 9.0), Div(date(2028, 6, 1), 9.0)])   # gone ex / past expiry
    t = 182 / 365
    want = 100 * np.exp(0.045) - 1.0 * np.exp(0.045 * 1.0 - 0.045 * t)
    assert dr.forward(100.0, [EXP])[0] == pytest.approx(want, rel=1e-12)
    assert dr.discount_factor([EXP])[0] == pytest.approx(np.exp(-0.04))
    assert _dr().forward(100.0, [EXP])[0] == pytest.approx(100 * np.exp(0.045))


def test_curve_is_linear_inside_and_flat_outside():
    c = Curve((1.0, 3.0), (0.01, 0.03))
    assert c.at([0.0, 2.0, 9.0]).tolist() == pytest.approx([0.01, 0.02, 0.03])
    assert Curve.of([]).at(5.0) == 0.0


def test_reprice_recovers_the_vol_on_the_right_forward():
    F, DF, T, vol = 104.0, 0.96, 1.0, 0.25
    K = np.array([90.0, 100.0, 110.0])
    is_call = np.array([False, True, True])
    px = Black76Pricer.price(F, K, T, vol, DF, is_call)
    quotes = pd.DataFrame({"instrument": ["a", "b", "c"], "strike": K, "expiry_date": [EXP] * 3, "T": T,
                           "is_call": is_call, "bid": px, "ask": px})
    mats = pd.DataFrame({"expiry_date": [EXP], "T": [T], "forward": [F], "discount_factor": [DF]})
    out = reprice(quotes, mats)
    assert out["bid_iv"].to_numpy() == pytest.approx([vol] * 3, abs=1e-9)
    assert "forward" not in out and "bid_delta" in out


@pytest.fixture(scope="module")
def name(repo):
    nid = repo.get_or_create_name_id(NameRecord(name="DR.A", chain_ric="0#DRA*.U"))
    repo.upsert_snapshot(SnapshotRecord(name_id=nid, snapshot_ts=TS, spot=100.0))
    repo.upsert_maturity_params(pd.DataFrame([{"name_id": nid, "snapshot_ts": TS, "expiry_date": EXP, "T": 1.0,
                                               "forward": 102.0, "discount_factor": 0.97}]))
    px = Black76Pricer.price(np.exp(0.045) * 100, 100.0, 1.0, 0.2, np.exp(-0.04), True)
    repo.insert_quotes(pd.DataFrame([{"name_id": nid, "snapshot_ts": TS, "instrument": "DRA100C", "strike": 100.0,
                                      "expiry_date": EXP, "T": 1.0, "is_call": True, "bid": px, "ask": px,
                                      "bid_iv": 0.3, "ask_iv": 0.3, "bid_delta": 0.5, "ask_delta": 0.5}]))
    return repo.get_name("DR.A")


def test_versions_in_force_and_missing_pieces(repo, name):
    with pytest.raises(DivRepoError, match="no currency"):
        load_div_repo(repo, name, ASOF)
    repo.update_name("DR.A", currency="EUR")
    rec = repo.get_name("DR.A")
    with pytest.raises(DivRepoError, match="no EUR discount curve"):
        load_div_repo(repo, rec, ASOF)
    repo.save_div_repo_version("discount", "EUR", date(2027, 1, 1), [{"tenor_years": 1.0, "rate": 0.02}])
    later = repo.save_div_repo_version("discount", "EUR", date(2027, 2, 1), [{"tenor_years": 1.0, "rate": 0.03}])
    dr = load_div_repo(repo, rec, ASOF)
    assert dr.discount.rates == (0.02,) and dr.repo.rates == (0.0,) and dr.divs == ()   # no repo, no divs: zero
    assert load_div_repo(repo, rec, date(2027, 3, 1)).discount.version_id == later
    repo.update_name("DR.A", currency=None)


@pytest.fixture(scope="module")
def client(repo, name, tmp_path_factory):
    app = create_app(runners={"fit": lambda p: []}, frontend_dist=tmp_path_factory.mktemp("dist"))
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        yield c


def test_routes_save_list_and_build_the_forward(client, repo, name):
    assert client.post("/api/div-repo/discount/usd", json={"as_of": "2027-01-01", "rates": []}).status_code == 400
    assert client.post("/api/div-repo/discount/USD", json={"as_of": "2027-01-01", "rates": []}).status_code == 400
    assert client.post("/api/div-repo/repo/DR.A", json={"as_of": "2027-01-01",
                                                       "divs": [{"ex_date": "2027-02-01", "amount": 1}]}).status_code == 400
    assert client.post("/api/div-repo/divs/NOPE.X", json={"as_of": "2027-01-01"}).status_code == 404
    r = client.post("/api/div-repo/discount/USD", json={"as_of": "2027-01-01", "note": "flat",
                                                        "rates": [{"tenor_years": 1, "rate": 0.04}]})
    assert r.status_code == 201 and r.json()["rates"] == [{"tenor_years": 1.0, "rate": 0.04}]
    client.post("/api/div-repo/repo/DR.A", json={"as_of": "2027-01-01", "rates": [{"tenor_years": 1, "rate": 0.005}]})
    assert [v["note"] for v in client.get("/api/div-repo/discount/USD").json()] == ["flat"]
    assert "USD" in client.get("/api/div-repo/currencies").json()

    fwd = client.get("/api/div-repo/forward", params={"name": "DR.A"}).json()
    assert fwd["error"] and fwd["rows"][0]["div_repo_forward"] is None            # no currency yet
    patched = client.patch("/api/names/DR.A", json={"currency": "USD", "forward_source": "div_repo"}).json()
    assert patched["currency"] == "USD" and patched["forward_source"] == "div_repo"
    fwd = client.get("/api/div-repo/forward", params={"name": "DR.A"}).json()
    row = fwd["rows"][0]
    assert fwd["error"] is None and fwd["versions"]["divs"] is None
    assert row["div_repo_forward"] == pytest.approx(100 * np.exp(0.045)) and row["implied_forward"] == 102.0
    assert row["div_repo_discount_factor"] == pytest.approx(np.exp(-0.04))


def test_smile_on_either_forward(client, repo, name):
    client.patch("/api/names/DR.A", json={"currency": "USD", "forward_source": "div_repo"})
    client.post("/api/div-repo/discount/USD", json={"as_of": "2027-01-01", "rates": [{"tenor_years": 1, "rate": 0.04}]})
    client.post("/api/div-repo/repo/DR.A", json={"as_of": "2027-01-01", "rates": [{"tenor_years": 1, "rate": 0.005}]})
    q = {"name": "DR.A", "snapshot_ts": TS.isoformat(), "expiry": EXP.isoformat()}
    implied = client.get("/api/smile", params={**q, "forward": "implied"}).json()
    assert implied["forward_source"] == "implied" and implied["quotes"]["bid_iv"] == [0.3]
    built = client.get("/api/smile", params=q).json()           # not fitted: the name's own setting
    assert built["forward_source"] == "div_repo" and built["implied_forward"] == 102.0
    assert built["params"]["forward"] == pytest.approx(100 * np.exp(0.045))
    assert built["quotes"]["bid_iv"][0] == pytest.approx(0.2, abs=1e-9)
    nid = name.name_id                                           # fitted on implied: the fit's forward wins
    repo.upsert_maturity_params(pd.DataFrame([{"name_id": nid, "snapshot_ts": TS, "expiry_date": EXP,
                                               "fit_status": "ok", "forward_source": None}]))
    assert client.get("/api/smile", params=q).json()["forward_source"] == "implied"


def test_maturities_alone_go_on_the_div_repo_forward(repo, name):
    """How a parent fitted on div repo hands a coupled run its forwards: maturities rebuilt, no quotes needed."""
    rec = repo.get_name("DR.A")
    quotes, built, dr = on_forward(repo, rec, TS, pd.DataFrame(), repo.fetch_maturity_params(rec.name_id, TS), "div_repo")
    assert quotes.empty and dr.currency == "USD"
    assert built["forward"].iloc[0] == pytest.approx(100 * np.exp(0.045))
    assert built["discount_factor"].iloc[0] == pytest.approx(np.exp(-0.04))


def test_coupled_run_on_div_repo_writes_only_smile_columns(repo, name):
    from vol_fitter.coupling.models import CouplingError
    from vol_fitter.orchestration.coupled_run import _store_on_own, own_snapshot
    rec = repo.get_name("DR.A")
    assert own_snapshot(repo, rec, None) == TS
    with pytest.raises(CouplingError):
        own_snapshot(repo, rec, datetime(2027, 1, 5))
    _store_on_own(repo, rec, TS, [{"expiry_date": EXP, "T": 9.9, "forward": 1.0, "discount_factor": 0.5,
                                   "sigma_atm": 0.21, "skew": -0.1, "kappa_put": 0.3, "kappa_call": 0.2,
                                   "smile_w": 0.7, "smile_fit_rmse": 0.001}])
    row = repo.fetch_maturity_params(rec.name_id, TS).iloc[0]
    assert (row["forward"], row["discount_factor"], row["sigma_atm"]) == (102.0, 0.97, 0.21)
    assert row["fit_method"] == "coupled" and row["forward_source"] == "div_repo" and row["T"] < 1.1


def test_parent_carry_follows_the_forward_it_was_fitted_on():
    from vol_fitter.etf.grid import MonthlyFit
    from vol_fitter.etf.parent import ParentFit
    from vol_fitter.orchestration.coupled_run import parent_carry
    fits = [MonthlyFit(EXP, 1.0, 104.0, 0.96, (0.2, 0.0, 0.0, 0.0), 0.7)]
    implied = parent_carry(ParentFit("P", TS, 100.0, None, fits))
    assert implied.source == "implied" and implied.forward(EXP) == pytest.approx(104.0)
    dr = _dr([Div(date(2027, 7, 5), 1.0)])
    marked = parent_carry(ParentFit("P", TS, 100.0, None, fits, dr))
    assert marked.source == "div_repo"
    assert marked.forward(EXP) == pytest.approx(dr.forward(100.0, [EXP])[0], rel=1e-12)
    assert marked.growth(EXP) == pytest.approx(np.exp(0.045), rel=1e-12)
