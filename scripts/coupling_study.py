"""Multi-expiry coupling study: fit the chain to one snapshot's monthly smiles, write the per-step table and plots.

Model and method: docs/plans/covered_call_coupling_plan.md. Reads vol_fitter's latest ok fit; writes nothing
to the database. Variants: A = exponential variance law on the clipped memory state, fixed skew; B = A plus the
state-dependent skew s_k(h) = s0 + beta_k (clip(h) - E h_k). Strict by default: a run whose accepted fit has a
binding guard stops there (later variants are not run) and prints where it binds.

Output in out/coupling/<name>_<snapshot>/: <variant>_lam<lambda>/ (steps.csv, step plots), lam_sensitivity.csv,
compare_runs.csv (per step: the --baseline runs and these), smile_T<n>.png (last expiry, input vs output),
surface_<variant>.png.

Usage:
    python scripts/coupling_study.py --underlying .NDX --snapshot-ts "2026-12-19 04:15:11" --n-expiries 6 --paths 200000
    python scripts/coupling_study.py --variants A --allow-mgf-binding      # diagnostics: accept binding fits
    python scripts/coupling_study.py --search-lam                          # fit lambda (scan + bounded search)
    python scripts/coupling_study.py --baseline linear=out/coupling/NDX_20261219_041511_linear_baseline.csv
    python scripts/coupling_study.py --synthetic                           # no database: made-up NDX-like smiles
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter.coupling import (CouplingConfig, CouplingError, calibrate, marginal_from_smile,  # noqa: E402
                                 steps_table, trials_table)
from vol_fitter.coupling.report import plot_smile_at, plot_surface, write_report  # noqa: E402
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


def compare_runs(baselines: dict[str, pd.DataFrame], runs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Per step k >= 2: vol RMS, vol max (|z| <= vol_z_max) and trimmed skew of Y_k for every run, the market's skew,
    and beta_skew for runs with the skew tilt."""
    tables = {**baselines, **runs}
    ref = next(iter(tables.values()))
    out = ref.loc[ref["step"] >= 2, ["step", "expiry"]].reset_index(drop=True)
    out["mkt_skew_trim"] = ref.loc[ref["step"] >= 2, "mkt_skew_trim"].to_numpy()
    for name, tab in tables.items():
        tab = tab[tab["step"] >= 2].reset_index(drop=True)
        if list(tab["step"]) != list(out["step"]):
            raise CouplingError(f"{name}: steps {list(tab['step'])} differ from {list(out['step'])}")
        out[f"{name}_rmse"] = tab["vol_rmse_pts"]
        out[f"{name}_max"] = tab["vol_max_pts"]
        out[f"{name}_skew"] = tab["model_skew_trim"]
        if "skew_tilt" in tab and bool(tab["skew_tilt"].iloc[0]):
            out[f"{name}_beta_skew"] = tab["beta_skew"]
    return out


def _variant_cfg(cfg: CouplingConfig, variant: str) -> CouplingConfig:
    if variant not in ("A", "B"):
        raise CouplingError(f"unknown variant {variant!r} (A or B)")
    return replace(cfg, skew_tilt=variant == "B")


def _bound_note(result) -> str:
    bad = [st.k for st in result.steps[1:] if st.status != "ok"]
    return f"\n(diagnostic: a guard binds at steps {bad})" if bad else ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--underlying", default=".NDX")
    parser.add_argument("--snapshot-ts", default=None, help="snapshot to use (default: the newest with an ok fit)")
    parser.add_argument("--n-expiries", type=int, default=6)
    parser.add_argument("--paths", type=int, default=CouplingConfig.n_paths)
    parser.add_argument("--seed", type=int, default=CouplingConfig.seed)
    parser.add_argument("--synthetic", action="store_true", help="made-up smiles, no database")
    parser.add_argument("--variants", default="A,B", help="comma list of A, B (run in order; strict stops at a failure)")
    parser.add_argument("--lam", type=float, default=CouplingConfig.lam, help="memory decay lambda, fixed")
    parser.add_argument("--search-lam", action="store_true", help="fit lambda instead (scan + bounded search)")
    parser.add_argument("--lam-sensitivity", default="0,1", help="variant A refitted at these lambdas ('' for none)")
    parser.add_argument("--z1-cut", type=float, default=CouplingConfig.z1_cut, help="step 1 on |z| <= cut; <= 0: no cut")
    parser.add_argument("--h-clip-sd", type=float, default=CouplingConfig.h_clip_sd,
                        help="clip the state at E h -/+ this many reference sds (from the first ATM vol); <= 0: none")
    parser.add_argument("--h-clip-q", type=float, default=0.0, help="clip at quantiles of h instead (superseded); 0: off")
    parser.add_argument("--clip-sd-sensitivity", default="",
                        help="variant A refitted at these clip multiples, e.g. 3,5,6 ('' for none)")
    parser.add_argument("--allow-mgf-binding", action="store_true",
                        help="diagnostics only: accept fits where a guard binds (labelled in the status column)")
    parser.add_argument("--baseline", action="append", default=[], metavar="NAME=CSV",
                        help="an earlier run's steps.csv to compare against (repeatable)")
    args = parser.parse_args()

    cfg = CouplingConfig(n_paths=args.paths, seed=args.seed, lam=None if args.search_lam else args.lam,
                         z1_cut=args.z1_cut if args.z1_cut > 0 else None,
                         h_clip_sd=args.h_clip_sd if args.h_clip_sd > 0 else None,
                         h_clip_q=args.h_clip_q if args.h_clip_q > 0 else None,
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
    out_dir = OUT_ROOT / f"{name}_{snap:%Y%m%d_%H%M%S}"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"\n{args.underlying if not args.synthetic else 'synthetic'} @ {snap}, {len(rows)} expiries, "
          f"{cfg.n_paths} paths, lambda {'fitted' if cfg.lam is None else cfg.lam}, z1 cut {cfg.z1_cut}, "
          f"h clip {cfg.h_clip_sd} sd_ref" + (f" / q {cfg.h_clip_q}" if cfg.h_clip_q else "") + f", {'diagnostic (guards may bind)' if args.allow_mgf_binding else 'strict'}")

    tag = "_diagnostic" if args.allow_mgf_binding else ""      # binding fits never pass for strict output
    results, tables, plots, failed = {}, {}, [], None
    for variant in [v.strip() for v in args.variants.split(",") if v.strip()]:
        vcfg = _variant_cfg(cfg, variant)
        try:
            res = calibrate(marginals, vcfg)
        except CouplingError as exc:
            failed = (variant, str(exc))
            print(f"\nrun {variant}: STOPPED, {exc}")
            break
        label = f"{variant}_lam{res.lam:g}{tag}"
        results[variant], tables[variant] = res, steps_table(res)
        run_dir = out_dir / label
        run_dir.mkdir(exist_ok=True)
        tables[variant].to_csv(run_dir / "steps.csv", index=False)
        trials = trials_table(res)
        if not trials.empty:
            trials.to_csv(run_dir / "lambda_scan.csv", index=False)
        plots += write_report(res, run_dir)
        with pd.option_context("display.width", 250, "display.max_columns", 40):
            print(f"\nrun {variant}: lambda {res.lam:.4f}; NIG s0 = {res.shape.s:.3f}, kappa0 = {res.shape.kappa:.3f}; "
                  f"step 1 keeps {res.z1_mass:.6f} of the market mass, shift {res.z1_shift:.3e}")
            print(tables[variant][["step", "expiry", "tau", "mkt_fwd_atm_vol", "v0", "c", "beta_skew", "cond_atm_vol",
                                   "h_sd_ref", "h_lo", "h_hi", "clip_lo_frac", "s_lo", "s_hi", "w1", "vol_rmse_pts", "vol_max_pts", "mkt_skew_trim",
                                   "model_skew_trim", "mgf_ratio", "skew_ratio", "status"]]
                  .to_string(index=False, float_format="%.4g"))

    sens = [float(x) for x in args.lam_sensitivity.split(",") if x.strip()]
    if sens:
        rows_s = []
        for lam in sens:
            try:
                res = calibrate(marginals, replace(_variant_cfg(cfg, "A"), lam=lam))
                rows_s.append({"lam": lam, "clip_sd": cfg.h_clip_sd, "sum_w1": sum(st.w1 for st in res.steps[1:]),
                               **{f"rmse_step{st.k}": st.vol_rmse for st in res.steps[1:]},
                               "binding_steps": " ".join(str(st.k) for st in res.steps[1:] if st.status != "ok"),
                               "error": ""})
            except CouplingError as exc:
                rows_s.append({"lam": lam, "clip_sd": cfg.h_clip_sd, "sum_w1": np.inf, "error": str(exc)})
        for m in [float(x) for x in args.clip_sd_sensitivity.split(",") if x.strip()]:
            try:
                res = calibrate(marginals, replace(_variant_cfg(cfg, "A"), h_clip_sd=m))
                rows_s.append({"lam": res.lam, "clip_sd": m, "sum_w1": sum(st.w1 for st in res.steps[1:]),
                               **{f"rmse_step{st.k}": st.vol_rmse for st in res.steps[1:]},
                               "binding_steps": " ".join(str(st.k) for st in res.steps[1:] if st.status != "ok"),
                               "error": ""})
            except CouplingError as exc:
                rows_s.append({"lam": cfg.lam, "clip_sd": m, "sum_w1": np.inf, "error": str(exc)})
        sens_df = pd.DataFrame(rows_s)
        sens_df.to_csv(out_dir / f"lam_sensitivity{tag}.csv", index=False)
        print("\nrun A, lambda (and clip multiple) sensitivity:")
        print(sens_df.to_string(index=False, float_format="%.4g", max_colwidth=160))

    baselines = {}
    for spec in args.baseline:
        bname, _, csv = spec.partition("=")
        baselines[bname] = pd.read_csv(csv)
    if tables:
        compare = compare_runs(baselines, tables)
        compare.to_csv(out_dir / f"compare_runs{tag}.csv", index=False)
        print("\nper step: vol RMS / max over |z| <= 2 (pts) and trimmed skew of Y_k")
        print(compare.to_string(index=False, float_format="%.3f"))
        j = len(marginals) - 1
        note = "".join(sorted({_bound_note(r) for r in results.values()}))
        plots.append(out_dir / f"smile_T{j + 1}{tag}.png")
        plot_smile_at({f"run {v}": r for v, r in results.items()}, j, plots[-1], note=note)
        for v, r in results.items():
            plots.append(out_dir / f"surface_{v}{tag}.png")
            plot_surface(r, f"run {v}", plots[-1], note=_bound_note(r))
    for p in plots:
        print(f"wrote {p}")
    if failed:
        sys.exit(f"run {failed[0]} stopped: a guard binds at the fit (see above)")


if __name__ == "__main__":
    main()
