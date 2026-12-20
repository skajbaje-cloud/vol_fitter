"""The reports routes list and serve the HTML files under out/ (no database needed)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from vol_fitter import config
from vol_fitter.web.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUT_DIR", tmp_path)
    with TestClient(create_app(frontend_dist=tmp_path / "no_dist")) as c:
        yield c


def _report(tmp_path, run, body="<html>report</html>"):
    d = tmp_path / "coupling" / run
    d.mkdir(parents=True)
    (d / "coupling_report.html").write_text(body, encoding="utf-8")


def test_no_reports_yet(client):
    assert client.get("/api/reports/coupling").json() == []


def test_lists_only_runs_with_a_report(client, tmp_path):
    _report(tmp_path, "NDX_20261219_041511")
    (tmp_path / "coupling" / "NDX_20261212_041500").mkdir()        # a run folder with no report
    (tmp_path / "coupling" / "loose.csv").write_text("x")
    runs = client.get("/api/reports/coupling").json()
    assert [r["run"] for r in runs] == ["NDX_20261219_041511"]


def test_serves_the_report_page(client, tmp_path):
    _report(tmp_path, "NDX_20261219_041511", "<html>hello</html>")
    r = client.get("/api/reports/coupling/NDX_20261219_041511")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.text == "<html>hello</html>"


@pytest.mark.parametrize("run", ["NDX_19990101_000000", "..", "..%2F..%2Fsecret"])
def test_unknown_run_is_404(client, tmp_path, run):
    _report(tmp_path, "NDX_20261219_041511")
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "coupling_report.html").write_text("nope")
    assert client.get(f"/api/reports/coupling/{run}").status_code == 404


def _gpiq_run(tmp_path, run="NDX_20261219_041511_test"):
    import json
    d = tmp_path / "gpiq" / run
    d.mkdir(parents=True)
    e = {"expiry": "2027-01-15", "T": 0.0717, "w": 0.7, "k": [-0.05, 0.0, 0.05], "vol": [0.22, 0.17, 0.15],
         "params": [0.17, 0.044, 0.025, 0.016], "ndx_params": [0.196, 0.039, 0.036, 0.009],
         "ndx_model": [0.24, 0.20, None]}
    (d / "gpiq_surface.json").write_text(json.dumps({"nav0": 27567.0, "spot": 27803.9, "expiries": [e],
                                                     "assumptions": ["test"], "z": [1.0, 0.0, -1.0]}))
    (d / "gpiq_surface_params.csv").write_text("expiry,forward_check,gpiq_fit_rmse_pts,gpiq_forward_ratio\n"
                                               "2027-01-15,-0.0001,0.11,1.0024\n")


def test_gpiq_runs_and_surface(client, tmp_path):
    _gpiq_run(tmp_path)
    (tmp_path / "gpiq" / "empty_run").mkdir()
    assert [r["run"] for r in client.get("/api/reports/gpiq").json()] == ["NDX_20261219_041511_test"]
    s = client.get("/api/reports/gpiq/NDX_20261219_041511_test").json()
    assert s["assumptions"] == ["test"] and s["nav0"] == 27567.0
    (e,) = s["expiries"]
    assert e["forward_check"] == -0.0001 and e["gpiq_fit_rmse_pts"] == 0.11
    assert len(e["gpiq_curve"]["k"]) == len(e["ndx_curve"]["vol"]) == 101
    atm = e["gpiq_curve"]["vol"][50]                     # z = 0: the ATM parameter
    assert abs(atm - 0.17) < 1e-12
    assert e["points"]["vol"] == [0.22, 0.17, 0.15]
    assert e["gpiq_curve"]["z"][50] == 0.0
    z_atm = e["points"]["z"][1]                          # k = 0: z = vol sqrt(T) / 2
    assert abs(z_atm - 0.5 * 0.17 * 0.0717 ** 0.5) < 1e-12
    m = e["ndx_model"]
    assert m["vol"] == [0.24, 0.20] and len(m["k"]) == len(m["z"]) == 2   # the missing vol is dropped
    assert m["k"][0] < 0 < m["z"][0]                     # z = +1 on the market smile is a low strike


def test_gpiq_unknown_run_is_404(client, tmp_path):
    _gpiq_run(tmp_path)
    assert client.get("/api/reports/gpiq/nope").status_code == 404
