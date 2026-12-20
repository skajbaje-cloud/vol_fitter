"""Study reports: self-contained HTML pages written under out/ by the study scripts.

The coupling report lives at out/coupling/<run>/coupling_report.html, one per
run (a name and snapshot, e.g. NDX_20261219_041511). The console lists the runs
and shows the chosen one in a frame.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from vol_fitter import config

router = APIRouter(prefix="/api/reports", tags=["reports"])

COUPLING_FILE = "coupling_report.html"


class ReportOut(BaseModel):
    run: str                 # folder name under out/coupling/
    modified: datetime       # when the report file was last written
    size_kb: int


def _coupling_root() -> Path:
    return config.OUT_DIR / "coupling"


def _coupling_reports() -> dict[str, Path]:
    root = _coupling_root()
    if not root.is_dir():
        return {}
    return {d.name: d / COUPLING_FILE for d in root.iterdir() if (d / COUPLING_FILE).is_file()}


@router.get("/coupling", response_model=list[ReportOut])
def coupling_reports() -> list[ReportOut]:
    """Runs that have a coupling report, newest report first."""
    out = [ReportOut(run=run, modified=datetime.fromtimestamp(p.stat().st_mtime), size_kb=p.stat().st_size // 1024)
           for run, p in _coupling_reports().items()]
    return sorted(out, key=lambda r: r.modified, reverse=True)


@router.get("/coupling/{run}")
def coupling_report(run: str) -> FileResponse:
    """The report page itself. Only runs from the listing are served, so no path outside out/coupling/ can be named."""
    path = _coupling_reports().get(run)
    if path is None:
        raise HTTPException(404, f"no coupling report for run {run!r}")
    return FileResponse(path, media_type="text/html", headers={"Cache-Control": "no-cache"})
