"""Coupled names: their strategy scripts, running them, and the surfaces they produced.

A coupled name (names.parent_name set, in the Underlyings tab) is fitted by running strategies/<name>.py on its
parent's latest fit (orchestration.coupled_run); every run leaves out/coupled/<name>/<parent snapshot>[_preview]/.
Saving a script runs its top-level code once (to check it defines one Strategy), so scripts can be saved only from
this machine: a request that came through a proxy or tunnel (it carries forwarding headers) is refused.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from vol_fitter import config
from vol_fitter.coupling.marginals import strike_of_z
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.strategy import StrategyError, load_strategy, safe_name, script_path
from vol_fitter.web.deps import get_fit_queue, get_repo, require_name
from vol_fitter.web.job_out import job_out
from vol_fitter.web.jobs import JobQueue
from vol_fitter.web.routes_reports import ReportOut, SmileCurve, _curve, _listing, _points
from vol_fitter.web.schemas import JobOut

router = APIRouter(prefix="/api/coupled", tags=["coupled"])

SURFACE_FILE = "surface.json"
FORWARDED = ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip", "cf-ray")
TEMPLATE = '''"""{name}: describe the fund here (shown with its surface).

Long one unit of the parent index per share; edit portfolio(), trade_dates() and trade().
"""
from datetime import date

from vol_fitter.etf.strategy import Call, Strategy, fridays


class {cls}(Strategy):
    fee = 0.0                    # expense ratio, per year
    surface_expiries = 6         # the surface is read at the parent's first six monthlies

    def portfolio(self):
        """Today's calls: size as a fraction of the holding (- short), strike as a fraction of today's spot."""
        return []

    def trade_dates(self, start, end):
        return fridays(start, end)

    def trade(self, book):
        book.sell_call(notional=0.05 * book.equity, strike=book.spot, expiry=book.friday(4))
'''


class CoupledOut(BaseModel):
    name: str
    parent_name: str
    script: str                      # file name under strategies/
    has_script: bool
    runs: list[ReportOut]


class ScriptOut(BaseModel):
    name: str
    path: str
    exists: bool
    source: str                      # the file, or a template when there is none yet
    editable: bool                   # False when the request came through a tunnel


class ScriptIn(BaseModel):
    source: str = Field(max_length=200_000)


class CoupledRunRequest(BaseModel):
    mode: Literal["preview", "latest", "snapshot"] = "preview"   # preview writes files only; the others the fit
    snapshot_ts: datetime | None = None   # mode "snapshot": a parent snapshot, or its own if it's on div repo


class StartCall(BaseModel):
    units: float
    strike: float
    strike_pct: float
    expiry: str
    value_pct: float                 # per share, % of the parent's spot (negative for a short)


class Payout(BaseModel):
    date: str
    cash: float                      # per share, in the fund's price
    index_units: float


class CoupledExpiry(BaseModel):
    expiry: str
    T: float
    w: float
    params: list[float]              # the coupled name's smile, fitted to the simulated prices
    parent_params: list[float]       # the parent's fit at the same expiry
    fit_rmse_pts: float
    forward: float
    forward_check: float             # E[NAV_T] against NAV_0 e^(-fee T) / DF_T, minus 1 (0 without distributions)
    model_forward: float | None = None      # on a div repo run: the model's forward at the name's own spot
    div_repo_forward: float | None = None   # ... and its div repo forward there
    points: SmileCurve
    curve: SmileCurve
    parent_curve: SmileCurve
    parent_model: SmileCurve | None


class CoupledSurface(BaseModel):
    name: str
    parent: str
    run: str
    snapshot_ts: datetime            # the parent's
    written: bool                    # stored as the name's fit (False: a preview)
    spot: float                      # the parent's
    nav0: float                      # in index units
    price: float                     # scaled to the strategy's price, if it gives one
    fee: float
    n_paths: int
    n_nodes: int
    assumptions: list[str]
    start: list[StartCall]
    log: list[dict]
    expiries: list[CoupledExpiry]
    on_snapshot_ts: datetime | None = None   # a div repo run: stored at the name's own snapshot, not the parent's
    on_spot: float | None = None
    parent_carry: str = "implied"    # the parent's carry: its implied forwards, or its marked div repo
    payouts: list[Payout] = []       # the fund's marked dividends the model paid


def _coupled(repo: VolFitterRepository, name: str):
    rec = require_name(repo, name)
    if not rec.parent_name:
        raise HTTPException(status_code=400, detail=f"{name} isn't coupled (set its parent in the Underlyings tab).")
    return rec


def _runs(name: str) -> dict[str, Path]:
    root = config.OUT_DIR / "coupled" / safe_name(name)
    return {d.name: d / SURFACE_FILE for d in root.iterdir() if (d / SURFACE_FILE).is_file()} if root.is_dir() else {}


def _local(request: Request) -> bool:
    return not any(h in request.headers for h in FORWARDED)


@router.get("", response_model=list[CoupledOut])
def list_coupled(repo: VolFitterRepository = Depends(get_repo)) -> list[CoupledOut]:
    out = []
    for r in repo.list_names():
        if r.parent_name:
            path = script_path(r.name, config.STRATEGY_DIR)
            out.append(CoupledOut(name=r.name, parent_name=r.parent_name, script=path.name, has_script=path.is_file(),
                                  runs=_listing(_runs(r.name))))
    return out


@router.get("/{name}/script", response_model=ScriptOut)
def get_script(name: str, request: Request, repo: VolFitterRepository = Depends(get_repo)) -> ScriptOut:
    _coupled(repo, name)
    path = script_path(name, config.STRATEGY_DIR)
    cls = "".join(c for c in safe_name(name).title() if c.isalnum()) or "Fund"
    source = path.read_text(encoding="utf-8") if path.is_file() else TEMPLATE.format(name=name, cls=cls)
    return ScriptOut(name=name, path=str(path), exists=path.is_file(), source=source, editable=_local(request))


@router.put("/{name}/script", response_model=ScriptOut)
def save_script(name: str, body: ScriptIn, request: Request, repo: VolFitterRepository = Depends(get_repo)) -> ScriptOut:
    """Check the script loads (it must define exactly one Strategy), then save it."""
    _coupled(repo, name)
    if not _local(request):
        raise HTTPException(status_code=403, detail="Strategy scripts can be saved only on the machine running the console.")
    path = script_path(name, config.STRATEGY_DIR)
    with tempfile.TemporaryDirectory() as tmp:
        trial = Path(tmp) / path.name
        trial.write_text(body.source, encoding="utf-8")
        try:
            load_strategy(trial)
        except StrategyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.source, encoding="utf-8", newline="\n")
    return ScriptOut(name=name, path=str(path), exists=True, source=body.source, editable=True)


@router.post("/{name}/run", response_model=JobOut, status_code=202)
def run(name: str, req: CoupledRunRequest, repo: VolFitterRepository = Depends(get_repo),
        fits: JobQueue = Depends(get_fit_queue)) -> JobOut:
    """Queue the strategy on the fit queue: a preview (files only) or a fit (stored as the name's surface)."""
    _coupled(repo, name)
    if req.mode == "snapshot" and req.snapshot_ts is None:
        raise HTTPException(status_code=400, detail="mode 'snapshot' needs a snapshot_ts.")
    ts = req.snapshot_ts.isoformat() if req.snapshot_ts else None
    return job_out(fits.submit("fit", name, {"name": name, "mode": req.mode, "snapshot_ts": ts}))


@router.get("/{name}/runs", response_model=list[ReportOut])
def runs(name: str, repo: VolFitterRepository = Depends(get_repo)) -> list[ReportOut]:
    _coupled(repo, name)
    return _listing(_runs(name))


@router.get("/{name}/runs/{run}", response_model=CoupledSurface)
def surface(name: str, run: str, repo: VolFitterRepository = Depends(get_repo)) -> CoupledSurface:
    """One run's surface. Only listed runs are served, so no path outside out/coupled/<name>/ can be named."""
    _coupled(repo, name)
    path = _runs(name).get(run)
    if path is None:
        raise HTTPException(status_code=404, detail=f"no run {run!r} of {name}")
    d = json.loads(path.read_text(encoding="utf-8"))
    z = d["z"]
    expiries = []
    for e in d["expiries"]:
        k_mkt, _ = strike_of_z(e["parent_params"], np.asarray(z, float), e["w"], e["T"])
        expiries.append(CoupledExpiry(
            expiry=e["expiry"], T=e["T"], w=e["w"], params=list(e["params"]), parent_params=list(e["parent_params"]),
            fit_rmse_pts=e["fit_rmse_pts"], forward=e["forward"], forward_check=e["forward_check"],
            model_forward=e.get("model_forward"), div_repo_forward=e.get("div_repo_forward"),
            points=_points(e["k"], e["vol"], e["T"]), curve=_curve(e["params"], e["w"], e["T"]),
            parent_curve=_curve(e["parent_params"], e["w"], e["T"]),
            parent_model=_points(k_mkt, [np.nan if v is None else v for v in e["parent_model"]], e["T"])))
    keys = ("name", "parent", "snapshot_ts", "written", "spot", "nav0", "price", "fee", "n_paths", "n_nodes",
            "assumptions", "start", "log")
    return CoupledSurface(run=run, expiries=expiries, on_snapshot_ts=d.get("on_snapshot_ts"), on_spot=d.get("on_spot"),
                          parent_carry=d.get("parent_carry", "implied"), payouts=d.get("payouts", []),
                          **{k: d[k] for k in keys})
