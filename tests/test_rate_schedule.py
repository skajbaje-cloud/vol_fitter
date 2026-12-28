"""Scheduled curve snaps on the `_test` database, with a fake queue and clock: they go first, fire once, and report honestly."""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime, time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from vol_fitter.db.models import NameRecord
from vol_fitter.rates import CurveDef
from vol_fitter.scheduling.models import WEEKDAYS_MASK
from vol_fitter.scheduling.scheduler import LAST_TICK_KEY, Scheduler, set_paused
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

NY = "America/New_York"


@dataclass
class Job:
    id: int
    kind: str
    name: str
    payload: dict
    status: str = "queued"
    error: str | None = None
    result: object = None


class Queue:
    def __init__(self):
        self.jobs, self.busy, self._ids = {}, set(), itertools.count(1)

    def has_live(self, kind, name):
        return (kind, name) in self.busy

    def submit(self, kind, name, payload=None, origin="manual"):
        j = Job(next(self._ids), kind, name, {**(payload or {}), "job_origin": origin})
        self.jobs[j.id] = j
        return j

    def submit_snapshot(self, name, chain_ric=None, origin="manual"):
        return self.submit("snapshot", name, origin=origin)

    def get(self, job_id):
        return self.jobs.get(job_id)

    def curve_job(self):
        return next(j for j in self.jobs.values() if j.name == "XTS TEST")      # other tests' curves fire too

    def order(self):
        return [(j.kind, j.name) for j in self.jobs.values() if j.name in ("XTS TEST", "RSC.A")]


@pytest.fixture(scope="module")
def curve_id(repo):
    cid = repo.save_rate_curve(CurveDef("XTS", "TEST", "X{tenor}=", ("1M", "1Y"), timezone=NY))
    name_id = repo.get_or_create_name_id(NameRecord(name="RSC.A", chain_ric="0#RSC*.U", timezone=NY))
    repo.replace_schedules([(name_id, [time(10, 15), time(12, 15)], WEEKDAYS_MASK, True)])
    set_paused(repo, False)
    yield cid
    repo.replace_rate_schedule(cid, [], WEEKDAYS_MASK, False)
    repo.replace_schedules([(name_id, [], WEEKDAYS_MASK, False)])


def _runs(repo):
    return {r.scheduled_for_utc: r for r in repo.recent_rate_runs(500) if r.name == "XTS TEST"}


def _at(repo, q, *when):
    return Scheduler(lambda: repo, q, now_fn=lambda: datetime(*when))


def test_new_curve_gets_the_two_usual_times(repo, curve_id):
    e = next(x for x in repo.list_rate_schedules() if x.name_id == curve_id)
    assert e.times == (time(10, 15), time(15, 15)) and e.days == WEEKDAYS_MASK and e.enabled and e.name == "XTS TEST"


def test_curve_goes_before_names_due_at_the_same_minute_and_fires_once(repo, curve_id):
    q = Queue()
    s = _at(repo, q, 2032, 3, 2, 15, 15, 5)                       # Tuesday 10:15 in New York (winter time)
    s.tick()
    s.tick()
    _at(repo, q, 2032, 3, 2, 15, 20).tick()                       # a restart inside the grace window
    assert q.order() == [("rates", "XTS TEST"), ("snapshot", "RSC.A")]
    job = q.curve_job()
    assert job.payload == {"curve_id": curve_id, "mode": "snap", "origin": "schedule", "job_origin": "schedule"}
    run = _runs(repo)[datetime(2032, 3, 2, 15, 15)]
    assert run.status == "queued" and run.local_label == "10:15 EST"
    job.status, job.result = "done", SimpleNamespace(status="ok", reason=None)
    s.tick()
    assert _runs(repo)[datetime(2032, 3, 2, 15, 15)].status == "done"


def test_unusable_curve_counts_as_a_failed_run(repo, curve_id):
    q = Queue()
    s = _at(repo, q, 2032, 3, 2, 20, 15, 5)                       # 15:15
    s.tick()
    job = q.curve_job()
    job.status, job.result = "done", SimpleNamespace(status="stale", reason="old values")
    s.tick()
    run = _runs(repo)[datetime(2032, 3, 2, 20, 15)]
    assert run.status == "failed" and run.reason == "stale: old values"


def test_summer_time_busy_pause_and_weekend(repo, curve_id):
    q = Queue()
    _at(repo, q, 2032, 6, 1, 14, 16).tick()                       # 10:15 EDT is 14:15 UTC
    assert ("rates", "XTS TEST") in q.order() and _runs(repo)[datetime(2032, 6, 1, 14, 15)].local_label == "10:15 EDT"
    q = Queue()
    q.busy.add(("rates", "XTS TEST"))
    _at(repo, q, 2032, 6, 2, 14, 16).tick()
    assert ("rates", "XTS TEST") not in q.order() and _runs(repo)[datetime(2032, 6, 2, 14, 15)].status == "skipped_busy"
    q = Queue()
    set_paused(repo, True)
    try:
        _at(repo, q, 2032, 6, 3, 14, 16).tick()
    finally:
        set_paused(repo, False)
    _at(repo, q, 2032, 6, 5, 14, 16).tick()                       # Saturday
    assert q.order() == [] and datetime(2032, 6, 3, 14, 15) not in _runs(repo)


def test_downtime_is_recorded_as_missed(repo, curve_id):
    repo.set_setting(LAST_TICK_KEY, "2032-06-08T08:00:00")
    assert _at(repo, Queue(), 2032, 6, 8, 15, 0).record_missed() >= 1
    assert _runs(repo)[datetime(2032, 6, 8, 14, 15)].status == "missed"


def test_schedule_over_http(repo, curve_id, tmp_path):
    app = create_app(frontend_dist=tmp_path)
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        row = next(r for r in c.get("/api/rates/schedule").json() if r["curve_id"] == curve_id)
        assert row["times"] == ["10:15", "15:15"] and row["next_fire_label"] and row["last_run"]["name"] == "XTS TEST"
        body = {"times": ["15:15", "09:40"], "days": ["Mon", "Wed"], "enabled": True}
        row = next(r for r in c.put(f"/api/rates/schedule/{curve_id}", json=body).json() if r["curve_id"] == curve_id)
        assert row["times"] == ["09:40", "15:15"] and row["days"] == ["Mon", "Wed"]
        assert "XTS TEST" in {u["name"] for u in c.get("/api/scheduler/status").json()["upcoming"]}
        # saving the curve's own settings must not undo its schedule
        settings = {k: v for k, v in next(x for x in c.get("/api/rates/curves").json() if x["curve_id"] == curve_id).items()}
        assert c.put(f"/api/rates/curves/{curve_id}", json={**settings, "days": 31, "enabled": True}).json()["days"] == 5
        assert c.put(f"/api/rates/schedule/{curve_id}", json={**body, "times": ["25:00"]}).status_code == 422
        assert c.put("/api/rates/schedule/999999", json=body).status_code == 404
