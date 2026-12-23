"""Fit a coupled name: its surface modelled from its parent's latest fit by its strategy script.

1. The parent's newest snapshot with ok fits (or the one asked for): its fitted monthlies, and its carry -- from its
   marked discount curve, repo and dividends if it was fitted on its div repo forward, else from the monthlies.
2. A dry run of the strategy gives its dates -> the grid; the monthlies up to the first one at or past its end.
3. Coupling run A on those monthlies (cached per snapshot), NIG sub-stepped grid paths, conditional call tables.
4. The strategy on every path -> NAV at the surface dates (the parent's first N monthlies) -> implied vols ->
   vol_fitter's smile fitted to them.
5. Stored as the coupled name's fit (maturity_params, fit_method "coupled"), and out/coupled/<name>/<snapshot>/ for the
   console (surface.json, the script as run). A preview writes the files only. Where it is stored follows the coupled
   name's forward_source:
   - implied: at the parent's snapshot_ts, with a snapshots row of its own (spot = NAV0, status "coupled").
   - div_repo: at the coupled name's own snapshot (its latest, or the one asked for), from the parent's newest fit
     taken at or before it. Only the smile columns are written there; the snapshot's spot, quotes and implied forwards
     stay as snapped, and views and fits build its forward from the div repo. The fund pays its own marked dividends
     (ex after that snapshot), in its price there.
"""
from __future__ import annotations

import hashlib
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
from vol_fitter.div_repo.source import check_source, load_div_repo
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
from vol_fitter.pricing.business_time import calendar_code, sessions_between, sessions_per_year, year_fraction

logger = get_logger(__name__)

LAM = 0.35                           # coupling run A's memory decay


def out_root():
    return config.OUT_DIR / "coupled"


def run_dir(name: str, snapshot_ts: datetime, preview: bool):
    return out_root() / safe_name(name) / f"{snapshot_ts:%Y%m%d_%H%M%S}{'_preview' if preview else ''}"


def _chain(parent: ParentFit, fits, monthly, cfg: CouplingConfig):
    """Calibrated once per set of monthlies: the key hashes what goes in, so a refit of the same snapshot (another
    forward, new params) calibrates afresh."""
    key = hashlib.sha1(repr([(f.expiry, f.T, f.forward, f.params, f.w) for f in fits]).encode()).hexdigest()[:10]
    cache = (out_root() / "_chains" /
             f"{safe_name(parent.name)}_{parent.snapshot_ts:%Y%m%d_%H%M%S}_{len(monthly)}m_{cfg.n_paths}_{key}.pkl")
    if cache.is_file():
        return pickle.loads(cache.read_bytes())
    t0 = time.time()
    res = calibrate(monthly, cfg)
    logger.info("coupling chain for %s, %d monthlies: %.0fs", parent.name, len(monthly), time.time() - t0)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(res))
    return res


def parent_carry(parent: ParentFit) -> Carry:
    if parent.div_repo is not None:
        return Carry.from_div_repo(parent.div_repo, parent.spot, parent.fits[-1].expiry)
    return Carry.of(parent.asof, parent.spot, parent.fits)


def model_surface(strategy: Strategy, parent: ParentFit, distributions=(), price: float | None = None):
    """Everything but the writing: (strategy run, grid dates, their business T, parent paths, carry, the monthlies'
    marginals, coupling config). distributions: (ex-date, cash per share) the fund pays, in its price `price`."""
    if len(parent.fits) < strategy.surface_expiries:
        raise CouplingError(f"{parent.name} has {len(parent.fits)} fitted monthlies, the strategy reads "
                            f"{strategy.surface_expiries}")
    session = preceding_session(parent.timezone)
    surface = [f.expiry for f in parent.fits[:strategy.surface_expiries]]
    carry = parent_carry(parent)
    trades, nodes = dates_needed(strategy, carry, surface, session, distributions)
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
    chain = _chain(parent, fits, monthly, cfg)
    laws = MonthLaws(chain.steps, chain.shape, chain.shape_loc[1], chain.lam)
    paths = simulate(pieces, laws, len(nodes), cfg.n_paths, seed=cfg.seed + 1)
    t0 = time.time()
    run = run_strategy(strategy, Fund(nodes, paths, carry, ForwardSim(pieces, laws)), carry, trades, surface, session,
                       distributions, price)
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
    target = own_snapshot(repo, rec, snapshot_ts) if on_div_repo(rec) else None
    if target is None:
        parent = load_parent(repo, rec.parent_name, snapshot_ts)
    else:
        parent_rec = repo.get_name(rec.parent_name)
        parent = load_parent(repo, rec.parent_name, latest_fitted_ts(repo, parent_rec.name_id, at_or_before=target))
    on = None if target is None else _on(repo, rec, target)
    divs = [] if on is None else [(d.ex_date, d.amount) for d in on["dr"].divs if d.ex_date > target.date()]
    run, nodes, T, paths, carry, monthly, cfg = model_surface(strategy, parent, divs, None if on is None else on["spot"])
    ts = target or parent.snapshot_ts
    out = run_dir(name, ts, preview=not write)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, out / "strategy.py")
    doc, rows = surface_json(name, strategy, parent, run, nodes, T, paths, carry, monthly, cfg, written=write, on=on)
    (out / "surface.json").write_text(doc, encoding="utf-8")
    pd.DataFrame(run.log).to_csv(out / "trade_log.csv", index=False)
    if write and target is None:
        _store(repo, rec.name_id, parent.snapshot_ts, rows, run.nav0 * run.scale)
    elif write:
        _store_on_own(repo, rec, target, rows)
    summaries = [ExpiryFitSummary(expiry_date=r["expiry_date"], status="ok",
                                  params=(r["sigma_atm"], r["skew"], r["kappa_put"], r["kappa_call"]),
                                  n_quotes=0, pct_inside=None, n_outliers=0, n_model_miss=0, anchor_snapshot_ts=None,
                                  anchor_lambda=0.0, flags=["coupled"]) for r in rows]
    logger.info("%s coupled to %s @ %s: %d expiries%s, %.0fs", name, parent.name, parent.snapshot_ts, len(rows),
                "" if write else " (preview)", time.time() - t0)
    return FitRunResult(name=name, snapshot_ts=ts, expiries=summaries, n_quotes=0, duration_sec=time.time() - t0)


def on_div_repo(rec) -> bool:
    return check_source(rec.forward_source) == "div_repo"


def own_snapshot(repo: VolFitterRepository, rec, snapshot_ts: datetime | None) -> datetime:
    """The coupled name's own snapshot a div repo run lands on: the one asked for, else its latest."""
    if snapshot_ts is not None:
        if repo.fetch_snapshot(rec.name_id, snapshot_ts) is None:
            raise CouplingError(f"{rec.name} has no snapshot at {snapshot_ts}")
        return pd.Timestamp(snapshot_ts).to_pydatetime()
    for ts in repo.list_snapshot_timestamps(rec.name_id):       # newest first; skip the surfaces of implied runs
        if (repo.fetch_snapshot(rec.name_id, ts) or {}).get("status") != "coupled":
            return pd.Timestamp(ts).to_pydatetime()
    raise CouplingError(f"{rec.name} is on its div repo forward but has no snapshot yet: snapshot it first")


def _on(repo: VolFitterRepository, rec, target: datetime) -> dict:
    """The own snapshot's spot and div repo forwards (raises if its div repo is missing)."""
    spot = (repo.fetch_snapshot(rec.name_id, target) or {}).get("spot")
    if spot is None:
        raise CouplingError(f"{rec.name} @ {target} has no spot")
    dr = load_div_repo(repo, rec, target.date())
    return {"snapshot_ts": target, "spot": float(spot), "dr": dr,
            "div_repo_forward": lambda d: float(dr.forward(float(spot), [d])[0])}


def _store_on_own(repo: VolFitterRepository, rec, ts: datetime, rows: list[dict]) -> None:
    """Smile columns only, at the coupled name's own snapshot; T from that snapshot's date."""
    T = year_fraction(ts.date(), [r["expiry_date"] for r in rows], rec.timezone)
    fit_ts = datetime.now().replace(microsecond=0)
    keep = ("expiry_date", "sigma_atm", "skew", "kappa_put", "kappa_call", "smile_w", "smile_fit_rmse")
    repo.upsert_maturity_params(pd.DataFrame([{**{k: r[k] for k in keep}, "T": float(t), "name_id": rec.name_id,
                                               "snapshot_ts": ts, "fit_ts": fit_ts, "fit_status": "ok",
                                               "smile_quality_flag": "ok", "fit_method": "coupled",
                                               "forward_source": "div_repo"} for r, t in zip(rows, T)]))


def _store(repo: VolFitterRepository, name_id: int, ts: datetime, rows: list[dict], spot: float) -> None:
    repo.upsert_snapshot(SnapshotRecord(name_id=name_id, snapshot_ts=ts, spot=spot, status="coupled"))
    fit_ts = datetime.now().replace(microsecond=0)
    repo.upsert_maturity_params(pd.DataFrame([{**r, "name_id": name_id, "snapshot_ts": ts, "fit_ts": fit_ts,
                                               "fit_status": "ok", "smile_quality_flag": "ok", "fit_method": "coupled",
                                               "forward_source": None}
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
            latest = own_snapshot(repo, rec, None) if on_div_repo(rec) else latest_fitted_ts(repo, parent.name_id)
            done = repo.fetch_maturity_params(rec.name_id, latest)
            done = done[done["fit_method"] == "coupled"] if "fit_method" in done else done
            if not done.empty and (done["fit_status"] == "ok").all():
                logger.info("%s: already fitted from %s @ %s", name, parent.name, latest)
                return []
        return [run_coupled(repo, name)]
    if mode in ("latest", "all"):
        return [run_coupled(repo, name)]
    raise ValueError(f"unknown fit mode '{mode}'")
