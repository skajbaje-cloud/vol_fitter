"""Fit a coupled ETF: its surface modelled from a parent's fit by its strategy script, starting from the last close.

1. The inputs (coupled_inputs): the last close both names have, the parent fit asked for (its newest if none), the
   script's calls and rule, and each name's contributed dividends and repo. Anything missing stops the run.
2. The parent's monthly smiles, as fitted, put on its close: forwards from its dividends and repo, time from that day.
3. Coupling run A on those monthlies (cached), NIG sub-stepped paths through every date the fund needs, conditional
   call tables. Every month's move has one shape (NIG skew and kurtosis), read from the parent's smile one month from
   the close: between the monthlies either side of it, or the first one's if that is further out.
4. The strategy on every path -> NAV at the surface dates (the parent's first N monthlies) -> implied vols ->
   vol_fitter's smile fitted to them.
5. Stored as the fund's fit (maturity_params, fit_method "coupled") on its own newest snapshot of the close's day, so
   its quotes and the surface line up; with no snapshot that day, at the close. The forward stored with each expiry is
   the fund's own, from its dividends and repo at that snapshot's spot (forward_source "marked"). The run's files go to
   out/coupled/<name>/<close>_<parent fit>/ for the console. A preview writes the files only.
"""
from __future__ import annotations

import hashlib
import pickle
import shutil
import time
from datetime import datetime, timedelta
from datetime import time as clock_time

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.coupling import CouplingConfig, calibrate, marginal_from_smile, nig
from vol_fitter.coupling.models import CouplingError, NigShape
from vol_fitter.db.models import SnapshotRecord
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.book import run_strategy
from vol_fitter.etf.coupled_report import surface_json
from vol_fitter.etf.grid import ONE_MONTH, interpolate_params
from vol_fitter.etf.nav import Fund
from vol_fitter.etf.parent import preceding_session
from vol_fitter.etf.paths import ForwardSim, MonthLaws, schedule, simulate
from vol_fitter.etf.strategy import safe_name, script_path
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.coupled_inputs import coupled_inputs
from vol_fitter.orchestration.models import CoupledInputs, ExpiryFitSummary, FitRunResult
from vol_fitter.orchestration.snapshot_run import UnregisteredNameError
from vol_fitter.pricing.business_time import calendar_code, sessions_between, sessions_per_year
from vol_fitter.rates.settle import NEW_YORK, from_market, to_market

logger = get_logger(__name__)

LAM = 0.35                           # coupling run A's memory decay
MODES = ("unfitted", "latest", "all", "preview")


def out_root():
    return config.OUT_DIR / "coupled"


def run_dir(x: CoupledInputs, preview: bool):
    return out_root() / safe_name(x.rec.name) / f"{x.close_date:%Y%m%d}_{x.parent_ts:%Y%m%d_%H%M%S}{'_preview' if preview else ''}"


def month_shape(x: CoupledInputs, cfg: CouplingConfig) -> NigShape:
    """The shape of every month's move, from the parent's smile one month out (a nearer expiry's is another horizon's)."""
    T = min(ONE_MONTH, x.fits[-1].T)
    params, w = interpolate_params(x.fits, T)
    return nig.fit_nig(marginal_from_smile(params, T, 1.0, w, x.close_date + timedelta(days=30), cfg), cfg)[0]


def _chain(x: CoupledInputs, monthly, shape: NigShape, cfg: CouplingConfig):
    """Calibrated once per set of monthlies, so funds with the same parent share it: the key hashes all that goes in."""
    key = hashlib.sha1(repr([shape, *((f.expiry, f.T, f.forward, f.params, f.w) for f in x.fits)]).encode()).hexdigest()[:10]
    cache = out_root() / "_chains" / f"{safe_name(x.parent.name)}_{x.close_date:%Y%m%d}_{len(monthly)}m_{cfg.n_paths}_{key}.pkl"
    if cache.is_file():
        return pickle.loads(cache.read_bytes())
    t0 = time.time()
    res = calibrate(monthly, cfg, shape)
    logger.info("coupling chain for %s, %d monthlies: %.0fs", x.parent.name, len(monthly), time.time() - t0)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(res))
    return res


def model_surface(x: CoupledInputs):
    """(strategy run, the nodes' business T, parent paths, the monthlies' marginals, coupling config)."""
    cfg = CouplingConfig(n_paths=x.strategy.n_paths, lam=LAM)
    code = calendar_code(x.parent.timezone)
    month_s = [int(n) for n in sessions_between(code, x.close_date, [f.expiry for f in x.fits])]
    node_s = [int(n) for n in sessions_between(code, x.close_date, x.nodes)]
    pieces = schedule(month_s, node_s)
    monthly = [marginal_from_smile(f.params, f.T, f.forward, f.w, f.expiry, cfg) for f in x.fits]
    shape = month_shape(x, cfg)
    chain = _chain(x, monthly, shape, cfg)
    laws = MonthLaws(chain.steps, shape, nig.fit_width(monthly[0], shape, cfg), chain.lam)
    paths = simulate(pieces, laws, len(x.nodes), cfg.n_paths, seed=cfg.seed + 1)
    t0 = time.time()
    run = run_strategy(x.strategy, Fund(x.nodes, paths, x.parent_carry, ForwardSim(pieces, laws)), x.parent_carry, x.trades,
                       x.surface, preceding_session(x.parent.timezone), x.fund_carry.divs, x.fund_close)
    logger.info("strategy on %d paths, %d nodes: %.0fs", cfg.n_paths, len(x.nodes), time.time() - t0)
    return run, np.array(node_s) / sessions_per_year(code), paths, monthly, cfg


def run_coupled(repo: VolFitterRepository, name: str, parent_ts: datetime | None = None, write: bool = True) -> FitRunResult:
    """parent_ts: the parent fit to couple to (None: its newest)."""
    t0 = time.time()
    rec = repo.get_name(name)
    if rec is None:
        raise UnregisteredNameError(f"'{name}' isn't registered")
    x = coupled_inputs(repo, rec, parent_ts)
    if x.holds:
        raise CouplingError(f"{name} is on hold: " + "; ".join(x.holds))
    run, T, paths, monthly, cfg = model_surface(x)
    snapshot_ts, spot = stored_at(repo, x)
    doc, rows = surface_json(x, run, T, paths, monthly, cfg, written=write, stored_ts=snapshot_ts)
    out = run_dir(x, preview=not write)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(script_path(name, config.STRATEGY_DIR), out / "strategy.py")
    (out / "surface.json").write_text(doc, encoding="utf-8")
    pd.DataFrame(run.log).to_csv(out / "trade_log.csv", index=False)
    if write:
        _store(repo, x, snapshot_ts, spot, rows)
    summaries = [ExpiryFitSummary(expiry_date=r["expiry_date"], status="ok",
                                  params=(r["sigma_atm"], r["skew"], r["kappa_put"], r["kappa_call"]),
                                  n_quotes=0, pct_inside=None, n_outliers=0, n_model_miss=0, anchor_snapshot_ts=None,
                                  anchor_lambda=0.0, flags=["coupled"]) for r in rows]
    logger.info("%s from the %s close, coupled to %s @ %s: %d expiries%s, %.0fs", name, x.close_date, x.parent.name,
                x.parent_ts, len(rows), "" if write else " (preview)", time.time() - t0)
    return FitRunResult(name=name, snapshot_ts=snapshot_ts, expiries=summaries, n_quotes=0, duration_sec=time.time() - t0)


def stored_at(repo: VolFitterRepository, x: CoupledInputs) -> tuple[datetime, float]:
    """(timestamp, spot) the surface is stored at: the fund's newest snapshot of the close's day, else the close."""
    zone = x.rec.timezone or NEW_YORK
    for ts in repo.list_snapshot_timestamps(x.rec.name_id):              # newest first
        day = to_market(ts, zone).date()
        if day < x.close_date:
            break
        snap = repo.fetch_snapshot(x.rec.name_id, ts) or {}
        if day == x.close_date and snap.get("status") != "coupled" and snap.get("spot"):
            return pd.Timestamp(ts).to_pydatetime(), float(snap["spot"])
    return from_market(datetime.combine(x.close_date, clock_time.fromisoformat(config.CLOSE_TIME)), zone), x.fund_close


def _store(repo: VolFitterRepository, x: CoupledInputs, ts: datetime, spot: float, rows: list[dict]) -> None:
    """The smile columns, with the fund's forwards at `spot`, in place of any fit there. A snapshot's own spot, quotes and
    implied forwards stay."""
    carry, common = x.fund_carry.at_spot(spot), {"name_id": x.rec.name_id, "snapshot_ts": ts}
    at_close = (repo.fetch_snapshot(x.rec.name_id, ts) or {}).get("status", "coupled") == "coupled"
    if at_close:
        repo.upsert_snapshot(SnapshotRecord(**common, spot=spot, status="coupled"))
    out, fit_ts = [], datetime.now().replace(microsecond=0)
    for r in rows:
        F, P = carry.forward(r["expiry_date"]), carry.discount(r["expiry_date"])
        out.append({**r, **common, "fit_forward": F, "fit_discount_factor": P, **({"forward": F, "discount_factor": P} if at_close else {}),
                    "fit_ts": fit_ts, "fit_status": "ok", "smile_quality_flag": "ok",
                    "fit_method": "coupled", "forward_source": "marked"})
    repo.replace_fit(x.rec.name_id, ts, pd.DataFrame(out))


def run_coupled_job(repo: VolFitterRepository, name: str, mode: str,
                    parent_ts: str | datetime | None = None) -> list[FitRunResult]:
    """The fit queue's entry for a coupled name. mode: "unfitted" (unless the last close is done already) | "preview"
    (files only) | any other: run and store. parent_ts: the parent fit to couple to (None: its newest)."""
    if mode == "snapshot":
        raise ValueError(f"{name} is coupled: its surface comes from the last close, not from a snapshot's quotes. Run it on the Coupled tab")
    if mode not in MODES:
        raise ValueError(f"unknown fit mode '{mode}'")
    ts = datetime.fromisoformat(parent_ts) if isinstance(parent_ts, str) else parent_ts
    if mode == "unfitted" and _done(repo, name, ts):
        logger.info("%s: already fitted from its last close", name)
        return []
    return [run_coupled(repo, name, ts, write=mode != "preview")]


def _done(repo: VolFitterRepository, name: str, parent_ts: datetime | None) -> bool:
    x = coupled_inputs(repo, repo.get_name(name), parent_ts)
    if x.holds:
        return False                             # let the run say what holds it
    fits = repo.fetch_maturity_params(x.rec.name_id, stored_at(repo, x)[0])
    return bool((fits["forward_source"] == "marked").any())
