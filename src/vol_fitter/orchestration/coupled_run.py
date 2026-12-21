"""Fit a coupled name: its surface modelled from its parent's latest fit by its strategy script.

1. The parent's newest snapshot with ok fits (or the one asked for): its fitted monthlies, carry from them.
2. A dry run of the strategy gives its dates -> the grid; the monthlies up to the first one at or past its end.
3. Coupling run A on those monthlies (cached per snapshot), NIG sub-stepped grid paths, conditional call tables.
4. The strategy on every path -> NAV at the surface dates (the parent's first N monthlies) -> implied vols ->
   vol_fitter's smile fitted to them.
5. Stored as the coupled name's fit at the parent's snapshot_ts (snapshots + maturity_params, fit_method "coupled"),
   and out/coupled/<name>/<snapshot>/ for the console (surface.json, the script as run). A preview writes the files only.
"""
from __future__ import annotations

import pickle
import shutil
import time
from datetime import datetime

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.coupling import CouplingConfig, calibrate, marginal_from_smile
from vol_fitter.coupling.models import CouplingError
from vol_fitter.db.models import SnapshotRecord
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.book import dates_needed, run_strategy
from vol_fitter.etf.coupled_report import surface_json
from vol_fitter.etf.grid import Carry
from vol_fitter.etf.nav import Fund
from vol_fitter.etf.parent import ParentFit, latest_fitted_ts, load_parent, preceding_session
from vol_fitter.etf.paths import ForwardSim, MonthLaws, schedule, simulate
from vol_fitter.etf.strategy import Strategy, load_strategy, safe_name, script_path
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.models import ExpiryFitSummary, FitRunResult
from vol_fitter.orchestration.snapshot_run import UnregisteredNameError
from vol_fitter.pricing.business_time import calendar_code, sessions_between, sessions_per_year

logger = get_logger(__name__)

LAM = 0.35                           # coupling run A's memory decay


def out_root():
    return config.OUT_DIR / "coupled"


def run_dir(name: str, snapshot_ts: datetime, preview: bool):
    return out_root() / safe_name(name) / f"{snapshot_ts:%Y%m%d_%H%M%S}{'_preview' if preview else ''}"


def _chain(parent: ParentFit, monthly, cfg: CouplingConfig):
    cache = (out_root() / "_chains" /
             f"{safe_name(parent.name)}_{parent.snapshot_ts:%Y%m%d_%H%M%S}_{len(monthly)}m_{cfg.n_paths}.pkl")
    if cache.is_file():
        return pickle.loads(cache.read_bytes())
    t0 = time.time()
    res = calibrate(monthly, cfg)
    logger.info("coupling chain for %s, %d monthlies: %.0fs", parent.name, len(monthly), time.time() - t0)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(res))
    return res


def model_surface(strategy: Strategy, parent: ParentFit):
    """Everything but the writing: (strategy run, grid dates, their business T, parent paths, carry, the monthlies'
    marginals, coupling config)."""
    if len(parent.fits) < strategy.surface_expiries:
        raise CouplingError(f"{parent.name} has {len(parent.fits)} fitted monthlies, the strategy reads "
                            f"{strategy.surface_expiries}")
    session = preceding_session(parent.timezone)
    surface = [f.expiry for f in parent.fits[:strategy.surface_expiries]]
    carry = Carry.of(parent.asof, parent.spot, parent.fits)
    trades, nodes = dates_needed(strategy, carry, surface, session)
    past = [i for i, f in enumerate(parent.fits) if f.expiry >= nodes[-1]]
    if not past:
        raise CouplingError(f"the strategy needs dates to {nodes[-1]}, past {parent.name}'s last fitted monthly")
    fits = parent.fits[:past[0] + 1]
    cfg = CouplingConfig(n_paths=strategy.n_paths, lam=LAM)
    code = calendar_code(parent.timezone)
    month_s = [int(x) for x in sessions_between(code, parent.asof, [f.expiry for f in fits])]
    node_s = [int(x) for x in sessions_between(code, parent.asof, nodes)]
    T = np.array(node_s) / sessions_per_year(code)
    pieces = schedule(month_s, node_s)
    monthly = [marginal_from_smile(f.params, f.T, f.forward, f.w, f.expiry, cfg) for f in fits]
    chain = _chain(parent, monthly, cfg)
    laws = MonthLaws(chain.steps, chain.shape, chain.shape_loc[1], chain.lam)
    paths = simulate(pieces, laws, len(nodes), cfg.n_paths, seed=cfg.seed + 1)
    t0 = time.time()
    run = run_strategy(strategy, Fund(nodes, paths, carry, ForwardSim(pieces, laws)), carry, trades, surface, session)
    logger.info("strategy on %d paths, %d nodes: %.0fs", cfg.n_paths, len(nodes), time.time() - t0)
    return run, nodes, T, paths, carry, monthly, cfg


def run_coupled(repo: VolFitterRepository, name: str, snapshot_ts: datetime | None = None,
                write: bool = True) -> FitRunResult:
    t0 = time.time()
    rec = repo.get_name(name)
    if rec is None:
        raise UnregisteredNameError(f"'{name}' isn't registered")
    if not rec.parent_name:
        raise CouplingError(f"{name} isn't coupled to a parent")
    path = script_path(name, config.STRATEGY_DIR)
    strategy = load_strategy(path)
    parent = load_parent(repo, rec.parent_name, snapshot_ts)
    run, nodes, T, paths, carry, monthly, cfg = model_surface(strategy, parent)
    out = run_dir(name, parent.snapshot_ts, preview=not write)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, out / "strategy.py")
    doc, rows = surface_json(name, strategy, parent, run, nodes, T, paths, carry, monthly, cfg, written=write)
    (out / "surface.json").write_text(doc, encoding="utf-8")
    pd.DataFrame(run.log).to_csv(out / "trade_log.csv", index=False)
    if write:
        _store(repo, rec.name_id, parent.snapshot_ts, rows, run.nav0 * _scale(strategy, run.nav0))
    summaries = [ExpiryFitSummary(expiry_date=r["expiry_date"], status="ok",
                                  params=(r["sigma_atm"], r["skew"], r["kappa_put"], r["kappa_call"]),
                                  n_quotes=0, pct_inside=None, n_outliers=0, n_model_miss=0, anchor_snapshot_ts=None,
                                  anchor_lambda=0.0, flags=["coupled"]) for r in rows]
    logger.info("%s coupled to %s @ %s: %d expiries%s, %.0fs", name, parent.name, parent.snapshot_ts, len(rows),
                "" if write else " (preview)", time.time() - t0)
    return FitRunResult(name=name, snapshot_ts=parent.snapshot_ts, expiries=summaries, n_quotes=0,
                        duration_sec=time.time() - t0)


def _scale(strategy: Strategy, nav0: float) -> float:
    return 1.0 if strategy.price is None else strategy.price / nav0


def _store(repo: VolFitterRepository, name_id: int, ts: datetime, rows: list[dict], spot: float) -> None:
    repo.upsert_snapshot(SnapshotRecord(name_id=name_id, snapshot_ts=ts, spot=spot, status="coupled"))
    fit_ts = datetime.now().replace(microsecond=0)
    repo.upsert_maturity_params(pd.DataFrame([{**r, "name_id": name_id, "snapshot_ts": ts, "fit_ts": fit_ts,
                                               "fit_status": "ok", "smile_quality_flag": "ok", "fit_method": "coupled"}
                                              for r in rows]))


def run_coupled_job(repo: VolFitterRepository, name: str, mode: str,
                    snapshot_ts: str | datetime | None = None) -> list[FitRunResult]:
    """The fit queue's entry for a coupled name. mode: "unfitted" (the parent's latest fitted snapshot, unless done
    already) | "latest" | "all" (both refit the latest) | "snapshot" (a parent snapshot_ts) | "preview" (latest, files
    only)."""
    ts = datetime.fromisoformat(snapshot_ts) if isinstance(snapshot_ts, str) else snapshot_ts
    if mode == "snapshot":
        if ts is None:
            raise ValueError("mode 'snapshot' needs a snapshot_ts")
        return [run_coupled(repo, name, ts)]
    if mode == "preview":
        return [run_coupled(repo, name, ts, write=False)]
    if mode == "unfitted":
        rec = repo.get_name(name)
        parent = repo.get_name(rec.parent_name) if rec and rec.parent_name else None
        if rec and parent:
            latest = latest_fitted_ts(repo, parent.name_id)
            done = repo.fetch_maturity_params(rec.name_id, latest)
            if not done.empty and (done["fit_status"] == "ok").all():
                logger.info("%s: already fitted from %s @ %s", name, parent.name, latest)
                return []
        return [run_coupled(repo, name)]
    if mode in ("latest", "all"):
        return [run_coupled(repo, name)]
    raise ValueError(f"unknown fit mode '{mode}'")
