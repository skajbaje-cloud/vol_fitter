"""Multi-expiry coupling study: fit the chain to one snapshot's monthly smiles, write the per-step table and plots.

Model and method: docs/plans/covered_call_coupling_plan.md. Reads vol_fitter's latest ok fit; writes nothing
to the database. Output in out/coupling/<name>_<snapshot>/: steps.csv (per step), lambda_scan.csv (the outer
search over the memory decay lambda), before_after.csv when --baseline is given, and PNGs.

Usage:
    python scripts/coupling_study.py --underlying .NDX
    python scripts/coupling_study.py --underlying .NDX --snapshot-ts "2026-12-19 04:15:11" --n-expiries 6 --paths 200000
    python scripts/coupling_study.py --synthetic           # no database: a made-up NDX-like term structure
    python scripts/coupling_study.py --lam 0.5             # fix lambda instead of fitting it
    python scripts/coupling_study.py --baseline out/coupling/NDX_20261219_041511_linear_baseline.csv
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter.coupling import (CouplingConfig, CouplingError, calibrate, marginal_from_smile,  # noqa: E402
                                 steps_table, trials_table)
from vol_fitter.coupling.report import plot_before_after, write_report  # noqa: E402
from vol_fitter.snapshot.expiry_filter import filter_expiries  # noqa: E402

OUT_ROOT = Path(__file__).resolve().parents[1] / "out" / "coupling"
_PARAMS = ["sigma_atm", "skew", "kappa_put", "kappa_call"]


def _latest_fitted_snapshot(repo, name_id: int, snapshot_ts) -> pd.DataFrame:
    """maturity_params of the requested snapshot, or of the newest one with any ok fit."""
    if snapshot_ts is not None:
        df = repo.fetch_maturity_params(name_id, pd.Timestamp(snapshot_ts).to_pydatetime())
        if df.empty:
            raise CouplingError(f"no maturity_params for snapshot {snapshot_ts}")
        return df
    for ts in repo.list_snapshot_timestamps(name_id):
        df = repo.fetch_maturity_params(name_id, ts)
        if (df["fit_status"] == "ok").any():
            return df
    raise CouplingError("no snapshot with an ok fit")


def _monthly_rows(df: pd.DataFrame, timezone: str | None, n: int, mode: str) -> pd.DataFrame:
    """The first n expiries the filter keeps; every one must be fitted ok and no month may be skipped."""
    df = filter_expiries(df, mode, timezone, col="expiry_date").sort_values("expiry_date").head(n)
    if len(df) < n:
        raise CouplingError(f"only {len(df)} {mode} expiries in the snapshot, {n} asked")
    bad = df[df["fit_status"] != "ok"]
    if not bad.empty:
        raise CouplingError(f"expiries without an ok fit: {[str(d) for d in bad['expiry_date']]}")
    if mode == "monthly":
        d = list(pd.to_datetime(df["expiry_date"]))
        gaps = [(str(a.date()), str(b.date())) for a, b in zip(d, d[1:])
                if (b.year * 12 + b.month) - (a.year * 12 + a.month) != 1]
        if gaps:
            raise CouplingError(f"missing monthly expiry between {gaps}")
    return df.reset_index(drop=True)


def load_db(underlying: str, snapshot_ts, n: int, cfg: CouplingConfig):
    from vol_fitter.db.engine import build_engine
    from vol_fitter.db.repository import VolFitterRepository

    repo = VolFitterRepository(build_engine())
    rec = repo.get_name(underlying)
    if rec is None:
        raise CouplingError(f"unknown underlying {underlying}")
    df = _latest_fitted_snapshot(repo, rec.name_id, snapshot_ts)
    snap = pd.Timestamp(df["snapshot_ts"].iloc[0])
    rows = _monthly_rows(df, rec.timezone, n, cfg.expiry_filter)
    return snap, rows


def synthetic_rows(n: int) -> tuple[pd.Timestamp, pd.DataFrame]:
    """NDX-like monthlies: ATM vol rising 19.6% -> 23%, skew ~0.045, put wing 0.037, call wing 0.01."""
    snap = pd.Timestamp("2026-12-19 04:00")
    rows = []
    for i in range(n):
        T = 0.0717 + i * 0.0833
        rows.append({"expiry_date": date(2027, 1, 15) + timedelta(days=28 * i), "T": T, "forward": 27885.0 * (1 + 0.004 * i),
                     "sigma_atm": 0.23 - 0.034 * (0.0717 / T) ** 0.5, "skew": 0.045, "kappa_put": 0.037,
                     "kappa_call": 0.010, "smile_w": 0.7, "fit_status": "ok"})
    return snap, pd.DataFrame(rows)


def before_after(table: pd.DataFrame, baseline_csv: Path) -> pd.DataFrame:
    """Per step: vol RMS / max and trimmed skew of Y_k, a baseline run's (step, vol_rmse_pts, vol_max_pts,
    model_skew_trim) vs this one's."""
    base = pd.read_csv(baseline_csv)
    if list(base["step"]) != list(table["step"]):
        raise CouplingError(f"baseline steps {list(base['step'])} differ from this run's {list(table['step'])}")
    return pd.DataFrame({
        "step": table["step"], "expiry": table["expiry"],
        "vol_rmse_before": base["vol_rmse_pts"], "vol_rmse_after": table["vol_rmse_pts"],
        "vol_max_before": base["vol_max_pts"], "vol_max_after": table["vol_max_pts"],
        "mkt_skew_trim": table["mkt_skew_trim"],
        "model_skew_before": base["model_skew_trim"], "model_skew_after": table["model_skew_trim"],
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--underlying", default=".NDX")
    parser.add_argument("--snapshot-ts", default=None, help="snapshot to use (default: the newest with an ok fit)")
    parser.add_argument("--n-expiries", type=int, default=6)
    parser.add_argument("--paths", type=int, default=CouplingConfig.n_paths)
    parser.add_argument("--seed", type=int, default=CouplingConfig.seed)
    parser.add_argument("--synthetic", action="store_true", help="made-up smiles, no database")
    parser.add_argument("--lam", type=float, default=None, help="fix the memory decay lambda (default: fitted)")
    parser.add_argument("--allow-mgf-binding", action="store_true",
                        help="diagnostics only: accept fits where the largest sigma sits on the MGF bound a - b")
    parser.add_argument("--baseline", type=Path, default=None,
                        help="a previous run's per-step CSV to compare against (before/after table and plot)")
    args = parser.parse_args()

    cfg = CouplingConfig(n_paths=args.paths, seed=args.seed,
                         mgf_bind_margin=None if args.allow_mgf_binding else CouplingConfig.mgf_bind_margin)
    if args.synthetic:
        snap, rows = synthetic_rows(args.n_expiries)
        name = "synthetic"
    else:
        snap, rows = load_db(args.underlying, args.snapshot_ts, args.n_expiries, cfg)
        name = re.sub(r"[^A-Za-z0-9]+", "", args.underlying)

    marginals = [marginal_from_smile([r[p] for p in _PARAMS], float(r["T"]), float(r["forward"]),
                                     0.0 if pd.isna(r["smile_w"]) else float(r["smile_w"]), r["expiry_date"], cfg)
                 for _, r in rows.iterrows()]
    result = calibrate(marginals, cfg, lam=args.lam)

    out_dir = OUT_ROOT / f"{name}_{snap:%Y%m%d_%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    table = steps_table(result)
    table.to_csv(out_dir / "steps.csv", index=False)
    trials = trials_table(result)
    if not trials.empty:
        trials.to_csv(out_dir / "lambda_scan.csv", index=False)
    plots = write_report(result, out_dir)
    compare = None
    if args.baseline is not None:
        compare = before_after(table, args.baseline)
        compare.to_csv(out_dir / "before_after.csv", index=False)
        plots.append(out_dir / "before_after.png")
        plot_before_after(compare, plots[-1])

    with pd.option_context("display.width", 200, "display.max_columns", 30):
        print(f"\n{args.underlying if not args.synthetic else 'synthetic'} @ {snap}, {len(rows)} expiries, "
              f"{cfg.n_paths} paths; NIG shape s = {result.shape.s:.3f}, kappa = {result.shape.kappa:.3f} "
              f"(W1 {result.shape_w1:.2e}); lambda = {result.lam:.4f}\n")
        if not trials.empty:
            print("lambda search (sum W1 and vol RMS per step, pts):")
            print(trials.drop(columns="error").to_string(index=False, float_format="%.5g") + "\n")
        print(table[["step", "expiry", "T", "tau", "mkt_atm_vol", "mkt_fwd_atm_vol", "v0", "c", "cond_atm_vol",
                     "w1", "vol_rmse_pts", "vol_max_pts", "mkt_skew_trim", "model_skew_trim", "mgf_ratio", "status"]]
              .to_string(index=False, float_format="%.5g"))
        if compare is not None:
            print(f"\nbefore ({args.baseline.name}) vs after:")
            print(compare.to_string(index=False, float_format="%.4g"))
    print(f"\nwrote {out_dir / 'steps.csv'}")
    for p in plots:
        print(f"wrote {p}")


if __name__ == "__main__":
    main()
