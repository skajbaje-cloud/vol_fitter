"""Contributed dividends and repo: stored once, read back exactly, tied to no curve, and in force from the name's newest snap."""
from __future__ import annotations

from datetime import date, datetime, time

import json

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.carry.service import CarryService
from vol_fitter.db.init_db import allow_nulls
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo
from vol_fitter.web.routes_carry import get_carry

EARLY, LATE = datetime(2026, 12, 23, 1, 15), datetime(2026, 12, 25, 1, 15)
DIVS = (MarkedDiv(date(2027, 1, 6), 1.65, "announced", date(2027, 1, 6), 1.65, False),
        MarkedDiv(date(2027, 4, 7), 0.1 + 0.2, "projected", date(2027, 4, 6), 1.65, True), MarkedDiv(date(2027, 5, 3), 0.25, "manual", None, None, True))


BODY = {"repo": 0.0042, "started_from": "forwards", "note": " looks right ", "dividends": [
    {"ex_date": "2027-01-06", "amount": 1.65, "kind": "announced", "lseg_ex_date": "2027-01-06", "lseg_amount": 1.65, "edited": False},
    {"ex_date": "2027-04-06", "amount": 0, "kind": "projected", "lseg_ex_date": "2027-04-06", "lseg_amount": 1.65, "edited": True}]}


@pytest.fixture(scope="module")
def name_id(repo):
    """A name with two priced snaps and no rate curve or discounting spread for its currency."""
    out = repo.get_or_create_name_id(NameRecord(name="CMARK.N", chain_ric="0#CMARK*.U", currency="XCM", timezone="America/New_York"))
    for ts in (EARLY, LATE):
        repo.upsert_snapshot(SnapshotRecord(out, ts, spot=310.0))
        repo.upsert_maturity_params(pd.DataFrame([dict(name_id=out, snapshot_ts=ts, expiry_date=date(2027, 6, 18), T=0.5, forward=312.0, discount_factor=0.98)]))
    return out


@pytest.fixture
def web(repo, tmp_path):
    """(client, what the carry service was sent, the status it answers with; 0: it's down)"""
    kept, status = [], [200]

    def service(req: httpx.Request) -> httpx.Response:
        if not status[0]:
            raise httpx.ConnectError("refused")
        kept.append((req.url.path, json.loads(req.content)))
        return httpx.Response(status[0], json={"carry_ids": {}} if status[0] == 200 else {"detail": "No XCM rate curve is set up."})

    app = create_app(frontend_dist=tmp_path)
    app.dependency_overrides[get_repo] = lambda: repo
    app.dependency_overrides[get_carry] = lambda: CarryService("http://carry", httpx.MockTransport(service))
    with TestClient(app) as c:
        yield c, kept, status


def test_saved_marks_come_back_exactly_and_apply_from_their_snap(repo, name_id):
    made = lambda ts, repo_, **kw: repo.save_carry_mark(CarryMark(name_id, ts, repo_, "forwards", DIVS, **kw))
    late, early, again = made(LATE, 0.0039, note="first"), made(EARLY, 0.0010), made(LATE, 0.1 / 3)
    at = lambda *t: repo.carry_mark_in_force(name_id, datetime(*t))
    assert at(2026, 12, 22) is None and at(2026, 12, 23, 9).mark_id == early
    got = at(2027, 1, 4)
    assert got.mark_id == again and got.repo == 0.1 / 3 and got.divs == DIVS                                          # to the last bit
    assert [m.mark_id for m in repo.list_carry_marks(name_id)] == [again, late, early] and repo.list_carry_marks(name_id)[1].note == "first"


def test_contributing_needs_no_curve_or_spread_and_applies_from_the_newest_snap(repo, name_id, web):
    c, kept, status = web
    n = len(c.get("/api/carry/CMARK.N/marks").json())
    r = c.post("/api/carry/CMARK.N/marks", json=BODY)
    out = r.json()
    assert r.status_code == 201 and out["warning"] is None and len(out["marks"]) == n + 1
    top = out["marks"][0]
    assert top["mark_id"] == out["mark_id"] and top["snapshot_ts"] == LATE.isoformat() and top["note"] == "looks right" and len(top["dividends"]) == 2
    assert repo.carry_mark_in_force(name_id, LATE).mark_id == out["mark_id"]
    path, copy = kept[0]
    assert path == "/contributions" and copy["mark_id"] == out["mark_id"] and copy["snapshot_ts"] == LATE.isoformat()
    assert copy["dividends"] == [{"ex_date": "2027-01-06", "amount": 1.65, "kind": "announced", "fixed": True}]         # a struck-out dividend isn't paid

    for answer, warned in ((409, False), (0, True)):                       # nothing to learn from; the service is down
        status[0] = answer
        r = c.post("/api/carry/CMARK.N/marks", json=BODY)
        assert r.status_code == 201 and bool(r.json()["warning"]) == warned                                             # the mark itself is safe
    assert c.post("/api/carry/CMARK.N/marks", json={**BODY, "repo": 43}).status_code == 422
    assert c.post("/api/carry/NOPE.N/marks", json=BODY).status_code == 404
    assert len(c.get("/api/carry/CMARK.N/marks").json()) == n + 3


def test_a_name_with_no_snaps_can_be_contributed_for(repo, web):
    c, kept, _ = web
    nid = repo.get_or_create_name_id(NameRecord(name="CNEW.N", chain_ric="0#CNEW*.U"))
    manual = [{"ex_date": "2027-03-01", "amount": 0.4, "kind": "manual", "lseg_ex_date": None, "lseg_amount": None, "edited": True}]
    r = c.post("/api/carry/CNEW.N/marks", json={"repo": 0, "started_from": "manual", "dividends": manual})
    today = datetime.combine(date.today(), time.min)
    assert r.status_code == 201 and r.json()["warning"] is None and not kept                                            # no snap to learn from
    assert r.json()["marks"][0]["snapshot_ts"] == today.isoformat() and r.json()["marks"][0]["dividends"][0]["amount"] == 0.4
    assert repo.carry_mark_in_force(nid, datetime.now()).mark_id == r.json()["mark_id"]                                 # its first snap will use it


def test_older_databases_are_opened_up(repo):
    with repo.engine.begin() as conn:
        conn.execute(text("DELETE FROM carry_mark_divs"))
        conn.execute(text("DELETE FROM carry_marks"))
        conn.execute(text("ALTER TABLE carry_marks MODIFY COLUMN curve_snap_id INT NOT NULL, MODIFY COLUMN level DOUBLE NOT NULL"))
    assert allow_nulls(repo.engine) == ["carry_marks.curve_snap_id", "carry_marks.level"] and allow_nulls(repo.engine) == []
