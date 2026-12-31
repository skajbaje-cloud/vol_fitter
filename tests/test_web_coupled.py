"""Coupled names over HTTP: registering one under a parent, its strategy script, its runs and their surfaces.

Real routes over the `<db>_test` database; scripts and runs in temporary folders. The coupled fit itself is faked
(it calibrates the parent's paths, minutes of work): only its routing is checked here.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from vol_fitter import config
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.etf.strategy import CoveredCall, load_strategy
from vol_fitter.orchestration import fit_run
from vol_fitter.orchestration.models import ClosesResult
from vol_fitter.web.app import create_app
from vol_fitter.web.deps import get_repo

TS = datetime(2027, 3, 1, 10, 0, 0)
RUNS: list[dict] = []                 # what the fit queue was asked for
SCRIPT = '''"""Test fund."""
from vol_fitter.etf.strategy import Strategy


class Fund(Strategy):
    fee = 0.001
'''


@pytest.fixture(scope="module")
def client(repo, tmp_path_factory):
    for n in ("CPL.PARENT", "CPL.KID", "CPL.OTHER"):
        repo.get_or_create_name_id(NameRecord(name=n, chain_ric=f"0#{n}*.U"))
    app = create_app(runners={"fit": lambda p: RUNS.append(p) or [], "closes": lambda p: ClosesResult(date(2027, 3, 1), ["CPL.KID"], 3, 0.1)},
                     frontend_dist=tmp_path_factory.mktemp("dist"))
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        yield c


def wait(client, job_id: int) -> dict:
    for _ in range(100):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("the job didn't finish")


@pytest.fixture()
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STRATEGY_DIR", tmp_path / "strategies")
    monkeypatch.setattr(config, "OUT_DIR", tmp_path / "out")
    return tmp_path


def test_coupling_a_name_and_its_checks(client):
    assert client.patch("/api/names/CPL.KID", json={"parent_name": "CPL.PARENT"}).json()["parent_name"] == "CPL.PARENT"
    assert client.patch("/api/names/CPL.KID", json={"parent_name": "CPL.KID"}).status_code == 400       # itself
    assert client.patch("/api/names/CPL.KID", json={"parent_name": "NOPE.X"}).status_code == 400        # unknown
    assert client.patch("/api/names/CPL.OTHER", json={"parent_name": "CPL.KID"}).status_code == 400     # coupled
    assert client.patch("/api/names/CPL.PARENT", json={"parent_name": "CPL.OTHER"}).status_code == 400  # a parent
    listed = {n["name"]: n["parent_name"] for n in client.get("/api/names").json()}
    assert listed["CPL.KID"] == "CPL.PARENT" and listed["CPL.OTHER"] is None
    new = client.post("/api/names", json=[{"name": "CPL.NEW", "chain_ric": "0#NEW*.U", "parent_name": "CPL.PARENT"}])
    assert new.status_code == 201 and new.json()[0]["parent_name"] == "CPL.PARENT"
    assert client.patch("/api/names/CPL.NEW", json={"parent_name": None}).json()["parent_name"] is None


def test_coupled_names_are_left_out_of_group_marks(client, repo):
    ids = {}
    for n in ("CPL.PARENT", "CPL.KID"):
        ids[n] = repo.get_name(n).name_id
        repo.upsert_snapshot(SnapshotRecord(name_id=ids[n], snapshot_ts=TS, spot=50.0))
        repo.upsert_maturity_params(pd.DataFrame([{"name_id": ids[n], "snapshot_ts": TS, "expiry_date": date(2027, 4, 16),
                                                   "T": 0.1, "skew": 0.05, "kappa_put": 0.03, "kappa_call": 0.01,
                                                   "fit_status": "ok"}]))
    marks = set(repo.fetch_marks(datetime(2027, 3, 2), 5)["name_id"])
    assert ids["CPL.PARENT"] in marks and ids["CPL.KID"] not in marks
    panel = set(repo.fetch_fit_panel()["name"])
    assert "CPL.PARENT" in panel and "CPL.KID" not in panel


def test_script_template_save_and_tunnel_refusal(client, folders):
    got = client.get("/api/coupled/CPL.KID/script").json()
    assert not got["exists"] and "class CplKid(CoveredCall):" in got["source"]
    (folders / "template.py").write_text(got["source"])
    assert isinstance(load_strategy(folders / "template.py"), CoveredCall)
    assert client.put("/api/coupled/CPL.KID/script", json={"source": "x = 1\n"}).status_code == 400
    assert client.put("/api/coupled/CPL.KID/script", json={"source": SCRIPT},
                      headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
    ok = client.put("/api/coupled/CPL.KID/script", json={"source": SCRIPT})
    assert ok.status_code == 200 and (folders / "strategies" / "CPL_KID.py").read_text() == SCRIPT
    assert client.get("/api/coupled/CPL.KID/script", headers={"cf-ray": "x"}).json()["editable"] is False
    assert client.get("/api/coupled/CPL.OTHER/script").status_code == 400          # not coupled
    listing = client.get("/api/coupled").json()
    assert [(c["name"], c["has_script"]) for c in listing if c["name"].startswith("CPL")] == [("CPL.KID", True)]


def test_runs_and_surface(client, folders):
    run = folders / "out" / "coupled" / "CPL_KID" / "20270301_100000_preview"
    run.mkdir(parents=True)
    p = [0.2, 0.05, 0.03, 0.01]
    z = np.linspace(-2.5, 2.5, 51).tolist()
    doc = {"name": "CPL.KID", "parent": "CPL.PARENT", "snapshot_ts": TS.isoformat(), "written": False, "spot": 100.0,
           "nav0": 98.0, "price": 98.0, "fee": 0.001, "n_paths": 1000, "n_nodes": 4, "z": z, "assumptions": ["a"],
           "start": [{"units": -0.05, "strike": 100.0, "strike_pct": 100.0, "expiry": "2027-03-19", "value_pct": -0.1}],
           "log": [{"date": "2027-03-05", "trade": True, "settled_pct": 0.0}],
           "expiries": [{"expiry": "2027-04-16", "T": 0.12, "w": 0.7, "k": [-0.1, 0.0, 0.1], "vol": [0.22, 0.2, None],
                         "params": p, "fit_rmse_pts": 0.1, "forward": 98.5, "forward_ratio": 1.005, "forward_check": 0.0,
                         "parent_params": p, "parent_model": [0.2] * 50 + [None], "parent_market": [0.2] * 51}]}
    (run / "surface.json").write_text(json.dumps(doc))
    assert [r["run"] for r in client.get("/api/coupled/CPL.KID/runs").json()] == ["20270301_100000_preview"]
    s = client.get("/api/coupled/CPL.KID/runs/20270301_100000_preview").json()
    e = s["expiries"][0]
    assert s["written"] is False and len(e["curve"]["z"]) == 101 and len(e["points"]["vol"]) == 2
    assert len(e["parent_model"]["vol"]) == 50
    assert client.get("/api/coupled/CPL.KID/runs/..%2F..").status_code == 404


def test_run_queues_a_fit_job_and_fits_route_to_the_coupled_run(client, repo, monkeypatch):
    job = client.post("/api/coupled/CPL.KID/run", json={"mode": "preview"})
    assert job.status_code == 202 and job.json()["kind"] == "fit"
    fit = client.post("/api/coupled/CPL.KID/run", json={"mode": "latest", "parent_ts": TS.isoformat()}).json()
    wait(client, fit["id"])
    assert RUNS[-1] == {"name": "CPL.KID", "mode": "latest", "parent_ts": TS.isoformat()}
    import vol_fitter.orchestration.coupled_run as cr
    seen = []
    monkeypatch.setattr(cr, "run_coupled_job", lambda r, name, mode, ts: seen.append((name, mode)) or [])
    assert fit_run.run_fit_job(repo, "CPL.KID", "preview") == [] and seen == [("CPL.KID", "preview")]


def test_get_closes_goes_to_the_lseg_queue_and_says_what_is_missing(client):
    job = client.post("/api/coupled/closes")
    assert job.status_code == 202 and job.json()["kind"] == "closes"
    assert wait(client, job.json()["id"])["closes_missing"] == ["CPL.KID"]


def test_one_broken_script_does_not_hide_the_other_funds(client, folders):
    (folders / "strategies").mkdir()
    client.patch("/api/names/CPL.OTHER", json={"parent_name": "CPL.PARENT"})
    (folders / "strategies" / "CPL_KID.py").write_text("raise RuntimeError('no')\n")
    listed = {c["name"]: c for c in client.get("/api/coupled").json()}
    assert "CPL_KID.py: RuntimeError: no" in listed["CPL.KID"]["holds"]
    assert any("no strategy script" in h for h in listed["CPL.OTHER"]["holds"]) and listed["CPL.OTHER"]["runs"] == []
    got = client.get("/api/coupled/CPL.KID/inputs", params={"parent_ts": "2020-01-01T00:00:00"}).json()
    assert "CPL.PARENT has no fit at 2020-01-01 00:00:00" in got["holds"]
    client.patch("/api/names/CPL.OTHER", json={"parent_name": None})


def test_one_snapshot_of_a_coupled_name_cannot_be_fitted(repo, client):
    with pytest.raises(ValueError, match="Run it on the Coupled tab"):
        fit_run.run_fit_job(repo, "CPL.KID", "snapshot", TS)
