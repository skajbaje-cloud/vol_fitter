"""Fit the per-expiry delta smile for stored snapshots and persist the results.

Usage:
    python scripts/fit_snapshot.py --underlying .STOXX50E                  # latest snapshot
    python scripts/fit_snapshot.py --underlying .STOXX50E --snapshot-ts "2026-11-06 12:38:55"
    python scripts/fit_snapshot.py --underlying .STOXX50E --all-unfitted   # oldest first, chaining anchors
    python scripts/fit_snapshot.py --underlying .STOXX50E --no-anchor
    python scripts/fit_snapshot.py --all-names --all-snapshots          # refit everything in time order (e.g. new smile width)

Needs the fit columns in MySQL: run `python -m vol_fitter.db.init_db` once
after pulling (it adds missing columns/tables, never drops anything).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter.db.engine import build_engine
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.orchestration.fit_run import run_all, run_fit, run_unfitted
from vol_fitter.orchestration.models import FitRunResult


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--underlying", default=".STOXX50E")
    parser.add_argument("--snapshot-ts", default=None, help="default: latest stored snapshot")
    parser.add_argument("--all-unfitted", action="store_true")
    parser.add_argument("--all-snapshots", action="store_true", help="refit every stored snapshot, oldest first")
    parser.add_argument("--all-names", action="store_true", help="every active registered name (ignores --underlying)")
    parser.add_argument("--no-anchor", action="store_true", help="ignore previous fits (no warm start/anchor)")
    return parser.parse_args()


def _print(result: FitRunResult) -> None:
    print(f"\n{result.name} @ {result.snapshot_ts}  ({result.n_quotes} quotes, {result.duration_sec:.1f}s)")
    print(f"{'expiry':<12}{'status':<8}{'inside':>8}{'n':>5}{'out':>5}{'miss':>5}"
          f"{'atm':>8}{'skew':>8}{'k_put':>8}{'k_call':>8}  anchor")
    for s in result.expiries:
        a = s.anchor_snapshot_ts.strftime("%m-%d %H:%M") if s.anchor_snapshot_ts else "-"
        print(f"{s.expiry_date!s:<12}{s.status:<8}{s.pct_inside:>8.1%}{s.n_quotes:>5}{s.n_outliers:>5}"
              f"{s.n_model_miss:>5}" + "".join(f"{v:>8.4f}" for v in s.params) + f"  {a}")


if __name__ == "__main__":
    args = _parse_args()
    repo = VolFitterRepository(build_engine())
    anchor = not args.no_anchor
    underlyings = [r.name for r in repo.list_names()] if args.all_names else [args.underlying]
    if args.all_names and args.all_snapshots:
        # Every (name, snapshot) in time order across names: the joint fit starts each name from its group's
        # marks of the previous day, so by the time a day is fitted, all earlier days are already refitted.
        jobs = sorted((ts, r.name) for r in repo.list_names() for ts in repo.list_snapshot_timestamps(r.name_id))
        t0 = time.time()
        for i, (ts, underlying) in enumerate(jobs, 1):
            try:
                r = run_fit(repo, underlying, ts, anchor=anchor)
                n_ok = sum(s.status == "ok" for s in r.expiries)
                print(f"[{i}/{len(jobs)} {time.time() - t0:6.0f}s] {underlying} {ts}: {n_ok}/{len(r.expiries)} ok, {r.duration_sec:.1f}s",
                      flush=True)
            except Exception as exc:  # one bad snapshot must not stop the whole refit
                print(f"[{i}/{len(jobs)}] {underlying} {ts}: FAILED {exc!r}", flush=True)
        sys.exit(0)
    for underlying in underlyings:
        if args.all_snapshots:
            results = run_all(repo, underlying, anchor=anchor)
        elif args.all_unfitted:
            results = run_unfitted(repo, underlying, anchor=anchor)
        else:
            ts = pd.Timestamp(args.snapshot_ts).to_pydatetime() if args.snapshot_ts else None
            results = [run_fit(repo, underlying, ts, anchor=anchor)]
        for r in results:
            _print(r)
        if not results:
            print(f"{underlying}: nothing to fit")
