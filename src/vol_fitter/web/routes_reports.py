"""Study outputs written under out/ by the study scripts.

Coupling: out/coupling/<run>/coupling_report.html, one self-contained page per run (a name and snapshot, e.g.
NDX_20261219_041511); the console lists the runs and shows the chosen one in a frame.
GPIQ surface: out/gpiq/<run>/gpiq_surface.json (scripts/gpiq_test_run.py); served as data with the fitted smiles
evaluated on a delta grid, for the console's charts.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.coupling.marginals import strike_of_z

router = APIRouter(prefix="/api/reports", tags=["reports"])

COUPLING_FILE = "coupling_report.html"
GPIQ_FILE = "gpiq_surface.json"
GPIQ_PARAMS_FILE = "gpiq_surface_params.csv"
CURVE_Z = np.linspace(-2.5, 2.5, 101)


class ReportOut(BaseModel):
    run: str                 # folder name under out/coupling/
    modified: datetime       # when the report file was last written
    size_kb: int


def _runs(folder: str, file: str) -> dict[str, Path]:
    """Run folder name -> its output file, for the runs under out/<folder>/ that have one."""
    root = config.OUT_DIR / folder
    if not root.is_dir():
        return {}
    return {d.name: d / file for d in root.iterdir() if (d / file).is_file()}


def _listing(runs: dict[str, Path]) -> list[ReportOut]:
    out = [ReportOut(run=run, modified=datetime.fromtimestamp(p.stat().st_mtime), size_kb=p.stat().st_size // 1024)
           for run, p in runs.items()]
    return sorted(out, key=lambda r: r.modified, reverse=True)


def _coupling_reports() -> dict[str, Path]:
    return _runs("coupling", COUPLING_FILE)


@router.get("/coupling", response_model=list[ReportOut])
def coupling_reports() -> list[ReportOut]:
    """Runs that have a coupling report, newest report first."""
    return _listing(_coupling_reports())


@router.get("/coupling/{run}")
def coupling_report(run: str) -> FileResponse:
    """The report page itself. Only runs from the listing are served, so no path outside out/coupling/ can be named."""
    path = _coupling_reports().get(run)
    if path is None:
        raise HTTPException(404, f"no coupling report for run {run!r}")
    return FileResponse(path, media_type="text/html", headers={"Cache-Control": "no-cache"})


class SmileCurve(BaseModel):
    k: list[float]                   # ln(K / F)
    vol: list[float]


class GpiqExpiry(BaseModel):
    expiry: str
    T: float                         # business years
    w: float                         # sigmoid width of both fits
    gpiq_params: list[float]         # (sigma_atm, skew, kappa_put, kappa_call), fitted to the simulated prices
    ndx_params: list[float]          # vol_fitter's NDX fit at the same expiry
    gpiq_fit_rmse_pts: float | None
    forward_check: float | None      # E[NAV_T] against NAV_0 e^(-fee T) / DF_T, minus 1
    gpiq_forward_ratio: float | None # E[NAV_T] / NAV_0
    points: SmileCurve               # implied vols of the simulated GPIQ prices
    gpiq_curve: SmileCurve           # the fitted smiles over |z| <= 2.5
    ndx_curve: SmileCurve


class GpiqSurface(BaseModel):
    run: str
    spot: float                      # NDX spot at the snapshot
    nav0: float                      # starting NAV, in NDX points
    assumptions: list[str]
    expiries: list[GpiqExpiry]


def _curve(params, w: float, T: float) -> SmileCurve:
    k, vol = strike_of_z(params, CURVE_Z, w, T)
    return SmileCurve(k=k.tolist(), vol=vol.tolist())


def _num(v) -> float | None:
    return None if v is None or not np.isfinite(v) else float(v)


@router.get("/gpiq", response_model=list[ReportOut])
def gpiq_runs() -> list[ReportOut]:
    """GPIQ surface runs, newest first."""
    return _listing(_runs("gpiq", GPIQ_FILE))


@router.get("/gpiq/{run}", response_model=GpiqSurface)
def gpiq_surface(run: str) -> GpiqSurface:
    path = _runs("gpiq", GPIQ_FILE).get(run)
    if path is None:
        raise HTTPException(404, f"no GPIQ surface for run {run!r}")
    d = json.loads(path.read_text(encoding="utf-8"))
    pfile = path.parent / GPIQ_PARAMS_FILE
    extra = pd.read_csv(pfile).set_index("expiry") if pfile.is_file() else pd.DataFrame()
    out = []
    for e in d["expiries"]:
        row = extra.loc[e["expiry"]] if e["expiry"] in extra.index else {}
        out.append(GpiqExpiry(
            expiry=e["expiry"], T=e["T"], w=e["w"], gpiq_params=list(e["params"]), ndx_params=list(e["ndx_params"]),
            gpiq_fit_rmse_pts=_num(row.get("gpiq_fit_rmse_pts")), forward_check=_num(row.get("forward_check")),
            gpiq_forward_ratio=_num(row.get("gpiq_forward_ratio")),
            points=SmileCurve(k=e["k"], vol=e["vol"]), gpiq_curve=_curve(e["params"], e["w"], e["T"]),
            ndx_curve=_curve(e["ndx_params"], e["w"], e["T"])))
    return GpiqSurface(run=run, spot=d["spot"], nav0=d["nav0"], assumptions=d.get("assumptions", []), expiries=out)
