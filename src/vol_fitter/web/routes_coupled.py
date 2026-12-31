"""Coupled ETFs: what each run would start from, their strategy scripts, running them, and the surfaces they produced.

A coupled name (names.parent_name set, in the Underlyings tab) is fitted by running strategies/<name>.py on one of its
parent's fits from the last close (orchestration.coupled_run); every run leaves a folder under out/coupled/<name>/.
Saving a script runs its top-level code once (to check it defines one Strategy), so scripts can be saved only from
this machine: a request that came through a proxy or tunnel (it carries forwarding headers) is refused.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request

from vol_fitter import config
from vol_fitter.coupling.marginals import strike_of_z
from vol_fitter.db.models import NameRecord
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.dates import live_calls
from vol_fitter.etf.parent import preceding_session
from vol_fitter.etf.strategy import StrategyError, load_strategy, safe_name, script_path
from vol_fitter.orchestration.coupled_inputs import coupled_inputs
from vol_fitter.web.deps import get_fit_queue, get_job_queue, get_repo, require_name
from vol_fitter.web.job_out import job_out
from vol_fitter.web.jobs import JobQueue
from vol_fitter.web.routes_reports import ReportOut, _curve, _listing, _points
from vol_fitter.web.schemas import JobOut
from vol_fitter.web.schemas_coupled import (
    CoupledExpiry, CoupledOut, CoupledRunRequest, CoupledSurface, HeldCall, ParentMonthOut, ScriptIn, ScriptOut,
)

router = APIRouter(prefix="/api/coupled", tags=["coupled"])

SURFACE_FILE = "surface.json"
FORWARDED = ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip", "cf-ray")
TEMPLATE = '''"""{name}: describe the fund here (shown with its surface). Long {parent}, sells calls on part of the holding.
"""
from datetime import date

from vol_fitter.etf.strategy import Call, CoveredCall


class {cls}(CoveredCall):
    # The fund's calls now, and the day they are complete up to. Update both together: a sale after book_date that has
    # already happened holds the run until it is entered here. Expired calls can stay, they are skipped.
    book_date = None             # e.g. date(2026, 12, 31)
    calls = [
        # weight (- short), {parent} strike in its dollars, maturity:
        # Call(-0.0485, 657.50, date(2027, 1, 8)),
    ]

    # Every sale after that.
    sell = 0.05                  # calls on this fraction of the stock holding
    every = "week"               # each Friday ("month": each third Friday)
    weeks = 4                    # expiring on the Friday this many weeks later
    strike = 1.00                # at this fraction of {parent}'s price that day

    fee = 0.0                    # expense ratio, per year
'''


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


def _fund(repo: VolFitterRepository, rec: NameRecord, parent_ts: datetime | None = None) -> CoupledOut:
    x = coupled_inputs(repo, rec, parent_ts)
    path = script_path(rec.name, config.STRATEGY_DIR)
    live = live_calls(x.strategy, x.close_date, preceding_session(x.parent.timezone)) if x.strategy and x.close_date else None
    used = {f.expiry for f in x.fits}
    return CoupledOut(
        name=rec.name, parent_name=rec.parent_name, script=path.name, has_script=path.is_file(),
        **{k: getattr(x, k) for k in ("last_session", "close_date", "fund_close", "parent_close", "parent_ts", "holds", "notes")},
        parent_fits=repo.list_fitted_snapshots(x.parent.name_id) if x.parent else [],
        months=[ParentMonthOut(**{k: getattr(m, k) for k in ("expiry", "status", "inside", "miss", "problem")}, used=m.expiry in used)
                for m in x.months],
        book_date=x.strategy.book_date if x.strategy else None,
        calls=[HeldCall(weight=c.weight, strike=c.strike, expiry=c.expiry, live=None if live is None else c in live)
               for c in (x.strategy.calls if x.strategy else [])],
        next_sale=x.trades[0] if x.trades else None, runs=_listing(_runs(rec.name)))


@router.get("", response_model=list[CoupledOut])
def list_coupled(repo: VolFitterRepository = Depends(get_repo)) -> list[CoupledOut]:
    """Every coupled name, with what a run on its parent's newest fit would start from."""
    return [_fund(repo, r) for r in repo.list_names() if r.parent_name]


@router.post("/closes", response_model=JobOut, status_code=202)
def get_closes(lseg: JobQueue = Depends(get_job_queue)) -> JobOut:
    """Queue fetching the last closes of every coupled name and its parent from LSEG."""
    return job_out(lseg.submit("closes", "closes"))


@router.get("/{name}/inputs", response_model=CoupledOut)
def inputs(name: str, parent_ts: datetime | None = None, repo: VolFitterRepository = Depends(get_repo)) -> CoupledOut:
    """The same for one name, on the parent fit asked for."""
    return _fund(repo, _coupled(repo, name), parent_ts)


@router.get("/{name}/script", response_model=ScriptOut)
def get_script(name: str, request: Request, repo: VolFitterRepository = Depends(get_repo)) -> ScriptOut:
    rec = _coupled(repo, name)
    path = script_path(name, config.STRATEGY_DIR)
    cls = "".join(c for c in safe_name(name).title() if c.isalnum()) or "Fund"
    source = path.read_text(encoding="utf-8") if path.is_file() else TEMPLATE.format(name=name, cls=cls, parent=rec.parent_name)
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
    ts = req.parent_ts.isoformat() if req.parent_ts else None
    return job_out(fits.submit("fit", name, {"name": name, "mode": req.mode, "parent_ts": ts}))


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
            marked_forward=e.get("marked_forward"),
            points=_points(e["k"], e["vol"], e["T"]), curve=_curve(e["params"], e["w"], e["T"]),
            parent_curve=_curve(e["parent_params"], e["w"], e["T"]),
            parent_model=_points(k_mkt, [np.nan if v is None else v for v in e["parent_model"]], e["T"])))
    keys = ("name", "parent", "snapshot_ts", "written", "spot", "nav0", "price", "fee", "n_paths", "n_nodes",
            "assumptions", "start", "log")
    return CoupledSurface(run=run, expiries=expiries, close_date=d.get("close_date"), stored_ts=d.get("stored_ts"),
                          payouts=d.get("payouts", []), **{k: d[k] for k in keys})
