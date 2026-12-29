"""Rate curves over HTTP and in the database (`<db>_test`), with a fake runner in LSEG's place."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from vol_fitter.orchestration import rate_run
from vol_fitter.rates import CurvePoint, CurveSnap
from vol_fitter.rates.lseg_curve import CurveSnapper
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

BODY = {"currency": "USD", "label": "SOFR", "ric_pattern": "USDSROIS{tenor}Z=R", "tenors": ["1m", "1Y"]}


def _snap(ts: datetime, status="ok", source="live", rate=0.04) -> CurveSnap:
    d = ts.date()
    pts = tuple(CurvePoint(t, d + timedelta(days=n), n / 365, rate * 100, rate) for t, n in (("1M", 30), ("1Y", 365)))
    return CurveSnap(ts, d, source, status, pts, None if status == "ok" else "why")


@pytest.fixture(scope="module")
def client(repo, tmp_path_factory):
    app = create_app(runners={"rates": lambda p: rate_run.run_rate_job(repo, p)}, frontend_dist=tmp_path_factory.mktemp("d"))
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def curve(client):
    r = client.post("/api/rates/curves", json=BODY)
    assert r.status_code == 201, r.text
    return r.json()


class _NoLseg:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def _finish(client, job) -> dict:
    for _ in range(100):
        j = client.get(f"/api/jobs/{job['id']}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.05)
    raise AssertionError("job never finished")


def test_curve_settings(client, curve):
    assert curve["name"] == "USD SOFR" and curve["tenors"] == ["1M", "1Y"] and curve["is_default"] and curve["in_force"] is None
    assert client.post("/api/rates/curves", json=BODY).status_code == 409
    for bad in ({"ric_pattern": "USDSROIS1YZ=R"}, {"tenors": ["1M", "1M"]}, {"tenors": ["1M"]}, {"timezone": "New York"},
                {"compounding": "monthly"}, {"currency": "usd"}):
        assert client.post("/api/rates/curves", json={**BODY, "label": "X", **bad}).status_code == 422, bad
    url = f"/api/rates/curves/{curve['curve_id']}"
    assert client.put(url, json={**BODY, "currency": "EUR"}).status_code == 400
    assert client.put(url, json={**BODY, "is_default": False}).status_code == 400
    assert client.put(url, json={**BODY, "tenors": ["1M", "6M", "1Y"]}).json()["tenors"] == ["1M", "6M", "1Y"]
    assert client.put("/api/rates/curves/999999", json=BODY).status_code == 404


def test_one_default_a_currency(client, repo):
    a = client.post("/api/rates/curves", json={**BODY, "currency": "GBP", "is_default": False}).json()
    assert a["is_default"]                                      # the first one always is
    b = client.post("/api/rates/curves", json={**BODY, "currency": "GBP", "label": "SONIA"}).json()
    assert {c.label: c.is_default for c in repo.list_rate_curves() if c.currency == "GBP"} == {"SOFR": False, "SONIA": True}
    assert b["is_default"]


def test_curve_in_force_skips_unusable_and_later_snaps(client, curve, repo):
    cid, t = curve["curve_id"], datetime(2027, 1, 5, 23, 15)
    first = repo.save_rate_snap(cid, _snap(t))
    repo.save_rate_snap(cid, _snap(t + timedelta(hours=1), "stale"))
    repo.save_rate_snap(cid, _snap(t + timedelta(hours=2), "failed"))
    last = repo.save_rate_snap(cid, _snap(t + timedelta(hours=5), rate=0.05), origin="schedule")
    at = lambda h: getattr(repo.curve_in_force(cid, t + timedelta(hours=h)), "snap_id", None)
    assert [at(-1), at(0), at(3), at(5), at(99)] == [None, first, first, last, last]
    got = repo.curve_in_force(cid, t + timedelta(hours=5))
    assert got.points == _snap(t + timedelta(hours=5), rate=0.05).points and got.origin == "schedule"

    listed = client.get(f"/api/rates/curves/{cid}/snaps").json()
    assert [s["status"] for s in listed] == ["ok", "failed", "stale", "ok"] and listed[0]["n_points"] == 2
    d = client.get(f"/api/rates/snaps/{first}").json()
    assert [p["tenor"] for p in d["points"]] == ["1M", "1Y"] and d["points"][1]["zero_rate"] == pytest.approx(0.04)
    assert client.get("/api/rates/snaps/999999").status_code == 404


def test_snap_and_backfill_jobs(client, curve, repo, monkeypatch):
    cid = curve["curve_id"]
    monkeypatch.setattr(rate_run, "LsegClient", _NoLseg)
    now = datetime.now().replace(microsecond=0)
    monkeypatch.setattr(CurveSnapper, "__init__", lambda self, client: None)
    monkeypatch.setattr(CurveSnapper, "snap", lambda self, c: _snap(now))
    j = _finish(client, client.post(f"/api/rates/curves/{cid}/snap").json())
    assert j["status"] == "done" and j["kind"] == "rates" and j["name"] == "USD SOFR" and j["rates"]["status"] == "ok"
    out = next(c for c in client.get("/api/rates/curves").json() if c["curve_id"] == cid)
    assert out["in_force"]["snap_id"] == j["rates"]["snap_id"] and out["sessions_old"] in (0, 1)

    days = [_snap(datetime(2027, 1, d, 6, 0), source="daily") for d in (6, 7)]
    asked = {}

    class Backfill:
        def __init__(self, client):
            pass

        def run(self, curve, start, end):
            asked.update(start=start, end=end)
            return days, ["2027-01-08: no value for 1Y"]
    monkeypatch.setattr(rate_run, "CurveBackfill", Backfill)
    url = f"/api/rates/curves/{cid}/backfill"
    j = _finish(client, client.post(url, json={"start": "2027-01-05", "end": "2027-01-08"}).json())
    assert asked == {"start": date(2027, 1, 5), "end": date(2027, 1, 8)}
    assert (j["rates"]["n_stored"], j["rates"]["n_already"], j["rates"]["reason"]) == (2, 0, "2027-01-08: no value for 1Y")
    j = _finish(client, client.post(url, json={"start": "2027-01-05", "end": "2027-01-08"}).json())
    assert (j["rates"]["n_stored"], j["rates"]["n_already"]) == (0, 2)      # stored days are never rewritten
    assert client.post(url, json={"start": "2027-01-08", "end": "2027-01-05"}).status_code == 400
    assert client.post("/api/rates/curves/999999/snap").status_code == 404


def test_rate_jobs_go_ahead_of_waiting_option_snaps(client, curve, monkeypatch):
    order = []

    def slow(p):
        order.append(p["name"])
        time.sleep(0.2)
    q = client.app.state.job_queue
    monkeypatch.setitem(q._runners, "snapshot", slow)
    monkeypatch.setitem(q._runners, "rates", lambda p: order.append("curve"))
    q.submit_snapshot("A")
    time.sleep(0.05)
    q.submit_snapshot("B")
    r = client.post(f"/api/rates/curves/{curve['curve_id']}/snap")
    again = client.post(f"/api/rates/curves/{curve['curve_id']}/snap")
    assert r.status_code == 202 and again.status_code == 409                # one at a time
    for _ in range(100):
        if len(order) == 3:
            break
        time.sleep(0.05)
    assert order == ["A", "curve", "B"]
