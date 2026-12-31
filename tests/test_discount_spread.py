"""Discounting spread: read back from made-up European quotes, and marked by the user from a given day on."""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.rates import CurveDef, CurvePoint, CurveSnap, CurveView, SettleClock, SpreadMark
from vol_fitter.rates.box import BoxSpread, suggestion
from vol_fitter.rates.market import NoCurveError, snap_rates
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

T0, SPOT = date(2026, 12, 24), 25_000.0
CLOCK = SettleClock(machine_tz="America/New_York")
EXPIRIES = (date(2027, 1, 4), date(2027, 3, 19), date(2027, 9, 17), date(2027, 12, 17), date(2028, 12, 15))
CURVE = (CurvePoint("1M", date(2027, 1, 24), 31 / 365, 4.3, 0.0425), CurvePoint("5Y", date(2031, 12, 24), 5.0, 4.6, 0.0455))


def quotes(d, noise=0.0, view=CurveView(CURVE, T0, CLOCK)) -> pd.DataFrame:
    """European calls and puts whose discounting is the curve + d; the time value cancels in C - P."""
    rng, rows = np.random.default_rng(1), []
    for e in EXPIRIES:
        tau = CLOCK.tau(e, T0)
        df = np.exp(-(view.z(e) + d) * tau)
        fwd = SPOT * np.exp((view.z(e) + 0.004) * tau)
        for k in SPOT * np.arange(0.6, 1.5, 0.05):
            tv = 0.03 * SPOT * np.exp(-((k / SPOT - 1) / 0.2) ** 2) + 5
            for is_call, intrinsic in ((True, df * (fwd - k)), (False, df * (k - fwd))):
                mid, w = max(intrinsic, 0) + tv + noise * rng.normal(), 2.0 + 0.02 * abs(k - SPOT)
                rows.append((e, k, is_call, mid - w / 2, mid + w / 2))
    return pd.DataFrame(rows, columns=["expiry_date", "strike", "is_call", "bid", "ask"])


def test_known_spread_comes_back():
    view = CurveView(CURVE, T0, CLOCK)
    pts = BoxSpread().by_expiry(quotes(0.0043), SPOT, view)
    assert [p.expiry for p in pts] == list(EXPIRIES[1:])                    # the 4 Jan expiry is too near to read
    assert [p.spread for p in pts] == pytest.approx([0.0043] * 4, abs=1e-7)
    assert pts[1].forward == pytest.approx(SPOT * np.exp((view.z(EXPIRIES[2]) + 0.004) * pts[1].tau), rel=1e-9)
    assert suggestion(pts) == pytest.approx(0.0043, abs=1e-7) and suggestion(pts[:1]) is None


def test_one_bad_quote_hardly_moves_it():
    q = quotes(0.0043, noise=0.2)
    q.loc[(q.expiry_date == EXPIRIES[3]) & q.is_call & np.isclose(q.strike, 0.8 * SPOT), ["bid", "ask"]] += 900.0
    assert suggestion(BoxSpread().by_expiry(q, SPOT, CurveView(CURVE, T0, CLOCK))) == pytest.approx(0.0043, abs=3e-4)


def test_discount_uses_the_marked_spread():
    e, tau = EXPIRIES[3], CLOCK.tau(EXPIRIES[3], T0)
    flat = CurveView(CURVE, T0, CLOCK, ((1.0, 0.0043),))
    assert flat.discount(e) == pytest.approx(np.exp(-(flat.z(e) + 0.0043) * tau), rel=1e-14)
    sloped = CurveView(CURVE, T0, CLOCK, ((2.0, 0.006), (0.5, 0.003)))
    assert sloped.d(e) == pytest.approx(0.003 + 0.003 * (tau - 0.5) / 1.5) and sloped.d(EXPIRIES[1]) == 0.003
    with pytest.raises(ValueError, match="no discounting spread"):
        CurveView(CURVE, T0, CLOCK).discount(e)


@pytest.fixture(scope="module")
def ndx(repo):
    ts = datetime(2026, 12, 25, 1, 15)
    curve_id = repo.save_rate_curve(CurveDef("XBX", "TEST", "B{tenor}=", ("1M", "5Y")))
    repo.save_rate_snap(curve_id, CurveSnap(datetime(2026, 12, 24, 6, 0), date(2026, 12, 23), "daily", "ok", CURVE, origin="backfill"))
    name_id = repo.get_or_create_name_id(NameRecord(name=".BOX", chain_ric="0#BOX*.U", currency="XBX", timezone="America/New_York"))
    repo.upsert_snapshot(SnapshotRecord(name_id, ts, spot=SPOT))
    q = quotes(0.0043)
    repo.insert_quotes(q.assign(name_id=name_id, snapshot_ts=ts, instrument=[f"B{i}" for i in range(len(q))], T=0.5))
    return ts


def test_mark_applies_from_its_time_and_not_before(repo, ndx):
    first = repo.save_spread_mark(SpreadMark("XBX", "OCC", datetime(2026, 12, 21), ((1.0, 0.0040),)))
    second = repo.save_spread_mark(SpreadMark("XBX", "OCC", datetime(2026, 12, 23), ((1.0, 0.0043),), note="NDX"))
    repo.save_spread_mark(SpreadMark("XBX", "CME", datetime(2026, 12, 22), ((1.0, 0.0010),)))
    at = lambda *t: repo.spread_in_force("XBX", "OCC", datetime(*t))
    assert at(2026, 12, 20) is None and at(2026, 12, 22, 9).mark_id == first and at(2026, 12, 23).mark_id == second
    assert [m.mark_id for m in repo.list_spread_marks("XBX", "OCC")] == [second, first]
    assert at(2026, 12, 22, 9).points == ((1.0, 0.0040),)                    # the later mark left it alone
    again = repo.save_spread_mark(SpreadMark("XBX", "OCC", datetime(2026, 12, 23), ((0.5, 0.005), (2.0, 0.004))))
    assert at(2026, 12, 24).mark_id == again                                 # same day: the last one entered
    rates = snap_rates(repo, "XBX", ndx)
    assert rates.mark.mark_id == again and rates.view.d(EXPIRIES[-1]) == pytest.approx(0.004, abs=2e-5)
    with pytest.raises(NoCurveError, match="Fill in past days"):
        snap_rates(repo, "XBX", datetime(2026, 12, 1))
    with pytest.raises(NoCurveError, match="No ZZZ rate curve"):
        snap_rates(repo, "ZZZ", ndx)


def test_over_http(repo, ndx, tmp_path):
    app = create_app(frontend_dist=tmp_path)
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        assert ".BOX" in c.get("/api/rates/box/names").json()
        out = c.get("/api/rates/box", params={"name": ".BOX", "snapshot_ts": ndx.isoformat()}).json()
        assert out["suggested"] == pytest.approx(0.0043, abs=1e-6) and len(out["points"]) == 4 and out["curve_source"] == "daily"
        assert c.get("/api/rates/box", params={"name": "NOPE"}).status_code == 404
        body = {"applies_from": "2026-12-28", "points": [{"tenor_years": 1, "spread": 0.0044}], "note": ""}
        marks = c.post("/api/rates/discount-spread/XBX", json=body)
        assert marks.status_code == 201 and marks.json()[0]["applies_from"] == "2026-12-28T00:00:00" and marks.json()[0]["note"] is None
        twice = {**body, "points": body["points"] * 2}
        assert c.post("/api/rates/discount-spread/XBX", json=twice).status_code == 422
        assert c.post("/api/rates/discount-spread/XBX", json={**body, "points": [{"tenor_years": 1, "spread": 43}]}).status_code == 422
        assert c.post("/api/rates/discount-spread/ZZZ", json=body).status_code == 404
        assert c.get("/api/rates/box", params={"name": ".BOX", "snapshot_ts": ndx.isoformat()}).json()["points"] == out["points"]    # a mark moves no box spread
