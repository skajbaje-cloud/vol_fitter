"""Contributed dividends and repo: stored once, read back exactly, in force from the snap they were judged on."""
from __future__ import annotations

from datetime import date, datetime

import httpx
import json
import pytest
from fastapi.testclient import TestClient

from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.carry.service import CarryService
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.rates import CurveDef, CurvePoint, CurveSnap, SpreadMark
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo
from vol_fitter.web.routes_carry import get_carry

EARLY, LATE = datetime(2026, 12, 23, 1, 15), datetime(2026, 12, 25, 1, 15)
CURVE = (CurvePoint("1M", date(2027, 1, 24), 31 / 365, 4.3, 0.0425), CurvePoint("5Y", date(2031, 12, 24), 5.0, 4.6, 0.0455))
DIVS = (MarkedDiv(date(2027, 1, 6), 1.65, "announced", date(2027, 1, 6), 1.65, False),
        MarkedDiv(date(2027, 4, 7), 0.1 + 0.2, "projected", date(2027, 4, 6), 1.65, True), MarkedDiv(date(2027, 5, 3), 0.25, "manual", None, None, True))


@pytest.fixture(scope="module")
def ids(repo):
    curve_id = repo.save_rate_curve(CurveDef("XCM", "TEST", "C{tenor}=", ("1M", "5Y")))
    snaps = [repo.save_rate_snap(curve_id, CurveSnap(datetime(2026, 12, d, 6, 0), date(2026, 12, d - 1), "daily", "ok", CURVE, origin="backfill")) for d in (22, 24)]
    spread = repo.save_spread_mark(SpreadMark("XCM", "OCC", datetime(2026, 12, 1), ((1.0, 0.0043),)))
    name_id = repo.get_or_create_name_id(NameRecord(name="CMARK.N", chain_ric="0#CMARK*.U", currency="XCM", timezone="America/New_York"))
    for ts in (EARLY, LATE):
        repo.upsert_snapshot(SnapshotRecord(name_id, ts, spot=310.0))
    return {"name": name_id, "snaps": [int(s) for s in snaps], "spread": spread}


def test_saved_marks_come_back_exactly_and_apply_from_their_snap(repo, ids):
    made = lambda ts, repo_, **kw: repo.save_carry_mark(CarryMark(ids["name"], ts, ids["snaps"][1], ids["spread"], 310.62, repo_, "forwards", DIVS, **kw))
    late, early, again = made(LATE, 0.0039, note="first"), made(EARLY, 0.0010), made(LATE, 0.1 / 3)
    at = lambda *t: repo.carry_mark_in_force(ids["name"], datetime(*t))
    assert at(2026, 12, 22) is None and at(2026, 12, 23, 9).mark_id == early
    got = at(2027, 1, 4)
    assert got.mark_id == again and got.repo == 0.1 / 3 and got.divs == DIVS and got.level == 310.62      # to the last bit
    assert [m.mark_id for m in repo.list_carry_marks(ids["name"])] == [again, late, early] and repo.list_carry_marks(ids["name"])[1].note == "first"


def test_contributing_over_http(repo, ids, tmp_path):
    kept, down = [], [False]

    def service(req: httpx.Request) -> httpx.Response:
        if down[0]:
            raise httpx.ConnectError("refused")
        kept.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"carry_ids": {}})

    app = create_app(frontend_dist=tmp_path)
    app.dependency_overrides[get_repo] = lambda: repo
    app.dependency_overrides[get_carry] = lambda: CarryService("http://carry", httpx.MockTransport(service))
    body = {"snapshot_ts": LATE.isoformat(), "curve_snap_id": ids["snaps"][1], "discount_mark_id": ids["spread"], "level": 311.0, "repo": 0.0042,
            "started_from": "forwards", "note": " looks right ", "dividends": [
                {"ex_date": "2027-01-06", "amount": 1.65, "kind": "announced", "lseg_ex_date": "2027-01-06", "lseg_amount": 1.65, "edited": False},
                {"ex_date": "2027-04-06", "amount": 0, "kind": "projected", "lseg_ex_date": "2027-04-06", "lseg_amount": 1.65, "edited": True}]}
    with TestClient(app) as c:
        n = len(c.get("/api/carry/CMARK.N/marks").json())
        r = c.post("/api/carry/CMARK.N/marks", json=body)
        out = r.json()
        assert r.status_code == 201 and out["warning"] is None and len(out["marks"]) == n + 1
        top = out["marks"][0]
        assert top["mark_id"] == out["mark_id"] and top["in_force"] and top["curve_snap_id"] == ids["snaps"][1] and top["note"] == "looks right" and len(top["dividends"]) == 2
        path, copy = kept[0]
        assert path == "/contributions" and copy["mark_id"] == out["mark_id"]
        assert copy["dividends"] == [{"ex_date": "2027-01-06", "amount": 1.65, "kind": "announced", "fixed": True}]     # a struck-out dividend isn't paid
        early = c.get("/api/carry/CMARK.N/marks", params={"snapshot_ts": "2026-12-23T09:00:00"}).json()
        assert [m["in_force"] for m in early].index(True) == len(early) - 1

        down[0] = True
        r = c.post("/api/carry/CMARK.N/marks", json=body)
        assert r.status_code == 201 and "isn't running" in r.json()["warning"]                                          # the mark itself is safe
        assert c.post("/api/carry/CMARK.N/marks", json={**body, "curve_snap_id": ids["snaps"][0]}).status_code == 409
        assert c.post("/api/carry/CMARK.N/marks", json={**body, "snapshot_ts": "2026-12-25T02:00:00"}).status_code == 404
        assert c.post("/api/carry/CMARK.N/marks", json={**body, "repo": 43}).status_code == 422
        assert c.post("/api/carry/NOPE.N/marks", json=body).status_code == 404
        assert len(c.get("/api/carry/CMARK.N/marks").json()) == n + 2
