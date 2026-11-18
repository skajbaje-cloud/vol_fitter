"""Masking test bench: how well does each fit method fill in a wing the market doesn't quote?

There's no ground truth for an empty wing, so make one. Take expiries whose wing is well
quoted today (>= 3 strikes with tight two-sided quotes beyond about 25 delta, and an
independent fit that is ok with >= 80% inside), hide that wing, refit, and measure how
far the recovered kappa lands from the unmasked independent fit.

Masks (applied to the wing beyond |z| > 0.67 of one expiry):
  delete    the wing quotes are removed
  wide10    their half-spread is widened 10x around the mid
  ask_only  their bids are removed (only offers left)

Methods: the independent per-expiry fit, and the joint fit over a grid of term-pull x group-band strengths.
Also reported, per name on the unmasked snapshot: how many quotes the joint fit leaves
outside compared with the independent fit (the cost of the term pull).

Reads the database only; writes nothing to it.

    python scripts/mask_bench.py                       # latest snapshot of every name
    python scripts/mask_bench.py --names .HSI AAPL.OQ --cases 3 --out bench.csv
"""
from __future__ import annotations

import argparse
import logging
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

WING_Z, MIN_QUOTES, MAX_HALF, MIN_INSIDE = 0.67, 3, 0.02, 0.8
WINGS = {"put": (2, lambda z: z > WING_Z), "call": (3, lambda z: z < -WING_Z)}
MASKS = ("delete", "wide10", "ask_only")
LAMS = (1e-3,)                     # term pull on skew/kappas; atm gets a tenth
BANDS = (0.0, 1e-3)                # group band on the kappas (0 = off)


def well_quoted(q: pd.DataFrame, wing: str) -> bool:
    z, bid, ask = (q[c].to_numpy(dtype=float) for c in ("z", "bid_iv", "ask_iv"))
    with np.errstate(invalid="ignore"):
        tight = np.isfinite(bid) & np.isfinite(ask) & (0.5 * (ask - bid) <= MAX_HALF)
    return len(np.unique(q["strike"].to_numpy()[tight & WINGS[wing][1](z)])) >= MIN_QUOTES


def mask(grp: pd.DataFrame, wing: str, how: str) -> pd.DataFrame:
    g = grp.copy()
    in_wing = WINGS[wing][1](g["z"].to_numpy())
    if how == "delete":
        return g[~in_wing].reset_index(drop=True)
    if how == "wide10":
        mid, half = 0.5 * (g["bid_iv"] + g["ask_iv"]), 0.5 * (g["ask_iv"] - g["bid_iv"])
        g.loc[in_wing, "bid_iv"] = np.maximum(mid - 10 * half, 1e-3)[in_wing]
        g.loc[in_wing, "ask_iv"] = (mid + 10 * half)[in_wing]
        return g
    if how == "ask_only":
        g.loc[in_wing, "bid_iv"] = np.nan
        return g
    raise ValueError(how)


def n_out(res, tol: float = 0.0) -> int:
    used = ~res.quotes["excluded"].to_numpy(dtype=bool)
    x = (res.quotes["v_ask"] + res.quotes["v_bid"]).to_numpy()[used]
    return int((x > max(tol, 1e-6)).sum())


def run_name(args: tuple) -> tuple[list[dict], list[dict]]:
    name, n_cases, seed, lams, bands = args
    logging.disable(logging.WARNING)
    from vol_fitter.bidask_fit import BidAskFitter, FitStatus
    from vol_fitter.db.engine import build_engine
    from vol_fitter.db.repository import VolFitterRepository
    from vol_fitter.joint_fit import JointConfig, JointFitter
    from vol_fitter.orchestration.fit_run import default_fit_config, fit_independent, fit_joint, group_reference
    from vol_fitter.smile import DeltaSmileModel, FitFrameBuilder

    repo = VolFitterRepository(build_engine())
    model, fitter = DeltaSmileModel(), BidAskFitter(default_fit_config())
    rec = repo.get_name(name)
    stamps = repo.list_snapshot_timestamps(rec.name_id)
    if not stamps:
        return [], []
    ts = stamps[0]
    frame = FitFrameBuilder().build(repo.fetch_quotes(rec.name_id, ts), repo.fetch_maturity_params(rec.name_id, ts))
    if frame.empty:
        return [], []
    ref = group_reference(repo, rec.group_name, ts)
    base = fit_independent(frame, model, fitter, {})            # sorted by expiry date = by T
    expiries = [b[0] for b in base]
    frames = [b[1] for b in base]
    T = np.array([float(f["T"].iloc[0]) for f in frames])

    variants = [(f"T{lt:g}/B{lb:g}", JointConfig(lam_term=(lt / 10, lt, lt, lt), lam_band=(0.0, 0.0, lb, lb)))
                for lt in lams for lb in bands]

    def joint(fr: list[pd.DataFrame], cfg: JointConfig):
        out = fit_joint(pd.concat(fr, ignore_index=True), model, fitter, ref, JointFitter(fitter, cfg))
        return {e: r for e, _, r, _ in out}

    # Cost of the term pull on the real (unmasked) snapshot.
    cost = []
    for label, cfg in variants:
        j = joint(frames, cfg)
        for e, b in zip(expiries, base):
            r = j[e]
            cost.append(dict(name=name, expiry=str(e), lam=label, n=r.n_quotes,
                             out_indep=n_out(b[2]), out_joint=n_out(r),
                             out10_indep=n_out(b[2], 0.1), out10_joint=n_out(r, 0.1)))

    rng = np.random.default_rng(seed)
    cases = []
    for wing, (k, _) in WINGS.items():
        good = [e for e, b in enumerate(base) if b[2].status == FitStatus.OK and b[2].pct_inside >= MIN_INSIDE
                and well_quoted(b[1], wing)]
        cases += [(int(e), wing, k) for e in rng.permutation(good)[:n_cases]]

    rows = []
    for e, wing, k in cases:
        truth = base[e][2].p
        for how in MASKS:
            g = mask(frames[e], wing, how)
            res_e = fitter.fit(model, g, model.initial_guess(g), model.bounds(), model_penalty=model.positivity_penalty)
            common = dict(name=name, group=rec.group_name, expiry=str(expiries[e]), T=T[e], wing=wing, mask=how,
                          truth=truth[k], start=ref.at([T[e]])[0][0, k], inside_indep=res_e.pct_inside)
            rows.append({**common, "method": "independent", "value": res_e.p[k], "inside": res_e.pct_inside})
            m_frames = frames[:e] + [g] + frames[e + 1:]
            for label, cfg in variants:
                r = joint(m_frames, cfg)[expiries[e]]
                rows.append({**common, "method": f"joint {label}", "value": r.p[k], "inside": r.pct_inside})
    return rows, cost


def summarise(df: pd.DataFrame, cost: pd.DataFrame | None) -> None:
    df = df.copy()
    df["abs_err"] = (df["value"] - df["truth"]).abs()
    df["d_inside"] = df["inside"] - df["inside_indep"]
    n_cases = df[df.method == "independent"].shape[0]
    print(f"\n{n_cases} masked cases ({df['name'].nunique()} names); |kappa error| in vol points at z = +/-1\n")
    agg = (df.groupby(["mask", "method"])
             .agg(median=("abs_err", lambda s: 100 * s.median()), p90=("abs_err", lambda s: 100 * s.quantile(0.9)),
                  d_inside=("d_inside", lambda s: 100 * s.mean()))
             .reset_index())
    print(agg.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    r = df[(df.method == "independent") & df["start"].notna()]
    if len(r):
        e = (r["start"] - r["truth"]).abs()
        print(f"\nyardstick -- the group start itself: median {100 * e.median():.2f}, p90 {100 * e.quantile(0.9):.2f}")
    if cost is not None and len(cost):
        c = cost.groupby("lam")[["n", "out_indep", "out_joint", "out10_indep", "out10_joint"]].sum()
        print("\nunmasked snapshots -- quotes outside, all names (strict edge / beyond 0.1 half-spread):")
        print(c.to_string())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--names", nargs="*", help="default: every active name")
    ap.add_argument("--cases", type=int, default=2, help="well-quoted expiries sampled per wing per name")
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--lams", type=float, nargs="*", default=list(LAMS), help="term-pull strengths to try")
    ap.add_argument("--bands", type=float, nargs="*", default=list(BANDS), help="group-band strengths to try")
    ap.add_argument("--out", help="write every row to this CSV (and the cost table to <out>.cost.csv)")
    ap.add_argument("--summary", help="skip fitting: summarise an earlier --out CSV")
    args = ap.parse_args()

    if args.summary:
        cost_path = args.summary + ".cost.csv"
        try:
            cost = pd.read_csv(cost_path)
        except FileNotFoundError:
            cost = None
        summarise(pd.read_csv(args.summary), cost)
        return
    from vol_fitter.db.engine import build_engine
    from vol_fitter.db.repository import VolFitterRepository
    names = args.names or [r.name for r in VolFitterRepository(build_engine()).list_names(active_only=True)]
    t0 = time.time()
    rows, cost = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, (part, c) in enumerate(pool.map(run_name, [(n, args.cases, args.seed, tuple(args.lams), tuple(args.bands)) for n in names]), 1):
            rows.extend(part)
            cost.extend(c)
            print(f"\r{i}/{len(names)} names, {len(rows)} rows, {time.time() - t0:.0f}s", end="", flush=True)
    df, cost_df = pd.DataFrame(rows), pd.DataFrame(cost)
    if args.out:
        df.to_csv(args.out, index=False)
        cost_df.to_csv(args.out + ".cost.csv", index=False)
    summarise(df, cost_df)


if __name__ == "__main__":
    main()
