"""The console's link to the carry service: calls passed on unchanged, failures put in words."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from vol_fitter.carry.service import CarryService
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_job_queue, get_repo
from vol_fitter.web.routes_carry import get_carry


def client(handler) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_repo] = lambda: pytest.fail("no database in these tests")
    app.dependency_overrides[get_carry] = lambda: CarryService("http://carry", httpx.MockTransport(handler))
    return TestClient(app)


def test_calls_pass_through():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.raw_path.decode(), req.content.decode()))
        return httpx.Response(200, json={"ok": req.url.path})

    with client(handler) as c:
        assert c.get("/api/carry/.NDX/schedule", params={"snapshot_ts": "2026-12-25T01:19:37"}).json() == {"ok": "/schedule/.NDX"}
        assert c.get("/api/carry/SPY.N/rlhf").json() == {"ok": "/rlhf/SPY.N"}
        assert c.get("/api/carry/SPY.N/schedule").json() == {"ok": "/schedule/SPY.N"}
        assert c.get("/api/carry/SPY.N/snap", params={"snapshot_ts": "2026-12-25T01:19:37"}).json() == {"ok": "/snap/SPY.N"}
        body = {"name": "SPY.N", "repo": 0.0043}
        for path in ("first-guess", "vols", "level", "dividends/fetch"):
            assert c.post(f"/api/carry/{path}", json=body).json() == {"ok": f"/{path}"}
    assert seen[0][1] == "/schedule/.NDX?snapshot_ts=2026-12-25T01%3A19%3A37"
    assert [json.loads(b) for *_, b in seen[4:]] == [body] * 4 and seen[2][1] == "/schedule/SPY.N"


@pytest.mark.parametrize("reply, status, says", [
    (httpx.Response(409, json={"detail": "Set a currency for X first."}), 409, "Set a currency"),
    (httpx.Response(422, json={"detail": [{"loc": ["body"], "msg": "bad"}]}), 422, "refused"),
    (httpx.Response(500, text="Internal Server Error"), 500, "refused"),
    (httpx.ConnectError("refused"), 503, "isn't running"), (httpx.ReadTimeout("slow"), 504, "too long")])
def test_failures_are_sentences(reply, status, says):
    def handler(req):
        if isinstance(reply, Exception):
            raise reply
        return reply

    with client(handler) as c:
        r = c.post("/api/carry/vols", json={})
        assert r.status_code == status and says in r.json()["detail"]
        assert c.get("/api/health").status_code == 200 and c.get("/api/logs").status_code == 200      # nothing else notices


def test_a_guess_may_take_longer_than_a_slider():
    waits = {}

    def handler(req: httpx.Request) -> httpx.Response:
        waits[req.url.path] = req.extensions["timeout"]["read"]
        return httpx.Response(200, json={})

    with client(handler) as c:
        for path in ("first-guess", "vols"):
            c.post(f"/api/carry/{path}", json={})
    assert waits == {"/first-guess": 60.0, "/vols": 10.0}


def test_no_dividend_fetch_while_a_snapshot_reads_lseg():
    class Busy:
        def list_jobs(self):
            return [type("J", (), {"status": "running"})()]

    with client(lambda req: httpx.Response(200, json=[])) as c:
        assert c.post("/api/carry/dividends/fetch", json={"names": ["SPY.N"]}).status_code == 200
        c.app.dependency_overrides[get_job_queue] = Busy
        assert c.post("/api/carry/dividends/fetch", json={"names": ["SPY.N"]}).status_code == 409
