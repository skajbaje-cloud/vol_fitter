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
