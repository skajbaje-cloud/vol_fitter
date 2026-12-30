"""Chart DeltaVD against Black delta across the smile, for chosen expiries of one name.

Strikes run from the 2-delta put to the 2-delta call in 2-delta steps (forward deltas, read off the fitted
smile). Top: option delta, Black and VD. Bottom: DeltaVD - Black delta, in delta points. It is the same for a
put and a call at the same strike. Uses the name's latest snapshot and its group's current dynamics coefficients
(the pooled ALL set if the group has none).

Usage:
    python scripts/plot_delta_vd.py                                   # .N225, Jan-27 and Jun-27
    python scripts/plot_delta_vd.py --name .N225 --months 2027-01 2027-06 --out delta_vd.png
    python scripts/plot_delta_vd.py --sticky-delta                    # all coefficients 0: the sticky-delta delta
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vol_fitter.dynamics import ALL_GROUPS, DynamicsCoefs
from vol_fitter.pricing import black76_formulas
from vol_fitter.pricing.vol_dynamics import VolDynamics
from vol_fitter.smile.delta_smile import smile_vol

CALL_DELTA = np.round(np.arange(0.98, 0.0, -0.02), 2)     # forward call-equivalent delta: 2P ... 50 ... 2C


def labels(c: np.ndarray) -> list[str]:
    return [f"{round((1 - x) * 100)}P" if x > 0.5 else ("50" if x == 0.5 else f"{round(x * 100)}C") for x in c]


def expiry_greeks(row: pd.Series, coefs: DynamicsCoefs) -> pd.DataFrame:
    """Black and VD greeks at the strikes of CALL_DELTA on the fitted smile in `row` (a maturity_params row)."""
    p = tuple(float(row[k]) for k in ("sigma_atm", "skew", "kappa_put", "kappa_call"))
    F, T, DF, w = (float(row[k]) for k in ("forward", "T", "discount_factor", "smile_w"))
    z = norm.ppf(CALL_DELTA)
    sig = smile_vol(p, z, w)
    K = F * np.exp(-z * sig * np.sqrt(T) + 0.5 * sig * sig * T)       # z = d1 at the strike's own vol
    is_call = CALL_DELTA <= 0.5
    g = black76_formulas.greeks(np.full_like(K, F), K, T, sig, DF, is_call, VolDynamics(p, coefs, w))
    return pd.DataFrame({"call_delta": CALL_DELTA, "strike": K, "vol": sig, "is_call": is_call,
                         "delta": g["delta"], "delta_vd": g["delta_vd"]})


def plot(panels: dict[str, pd.DataFrame], title: str, out: Path) -> None:
    fig, ax = plt.subplots(2, len(panels), figsize=(6.5 * len(panels), 7), sharex=True,
                           gridspec_kw={"height_ratios": [2, 1]}, squeeze=False)
    x = np.arange(len(CALL_DELTA))
    tick = x[::4]
    for j, (name, d) in enumerate(panels.items()):
        top, bot = ax[0, j], ax[1, j]
        for side in (~d.is_call, d.is_call):                 # draw puts and calls apart: no line across ATM
            top.plot(x[side], d.delta[side], color="#888888", lw=1.5, label="Black delta" if side.iloc[-1] else None)
            top.plot(x[side], d.delta_vd[side], color="#1f5fbf", lw=2, label="DeltaVD" if side.iloc[-1] else None)
        top.axhline(0, color="black", lw=0.5)
        top.set_title(name)
        top.set_ylabel("option delta")
        top.grid(alpha=0.3)
        top.legend(loc="upper left", frameon=False)
        bot.bar(x, 100 * (d.delta_vd - d.delta), color="#1f5fbf", width=0.7)
        bot.axhline(0, color="black", lw=0.5)
        bot.set_ylabel("DeltaVD − Black (delta pts)")
        bot.grid(alpha=0.3, axis="y")
        bot.set_xticks(tick, [labels(CALL_DELTA)[i] for i in tick])
        bot.set_xlabel("strike, by forward delta")
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(out, dpi=150)
    print(f"wrote {out}")


def main() -> None:
    from vol_fitter.db.engine import build_engine
    from vol_fitter.db.repository import VolFitterRepository

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default=".N225")
    ap.add_argument("--months", nargs="+", default=["2027-01", "2027-06"], help="expiry months, YYYY-MM")
    ap.add_argument("--out", type=Path, default=Path("delta_vd.png"))
    ap.add_argument("--sticky-delta", action="store_true", help="ignore the stored coefficients, use all 0")
    args = ap.parse_args()

    repo = VolFitterRepository(build_engine())
    rec = repo.get_name(args.name)
    if rec is None:
        sys.exit(f"no name {args.name!r}")
    ts = repo.list_snapshot_timestamps(rec.name_id)[0]
    mp = repo.fetch_maturity_params(rec.name_id, ts)
    mp = mp[mp.fit_status == "ok"]

    dyn = repo.fetch_current_dynamics().set_index("group_name")
    group = rec.group_name if rec.group_name in dyn.index else ALL_GROUPS
    coefs = DynamicsCoefs.from_mapping(dyn.loc[group])
    if args.sticky_delta:
        group, coefs = "sticky delta", DynamicsCoefs()
    print(f"{args.name} snapshot {ts}, coefficients: {group} {coefs}")

    panels = {}
    for m in args.months:
        rows = mp[pd.to_datetime(mp.expiry_date).dt.strftime("%Y-%m") == m]
        if rows.empty:
            print(f"no ok fit for an expiry in {m}")
            continue
        row = rows.sort_values("n_fit_quotes").iloc[-1].fillna({"smile_w": 0.0})          # the best-quoted expiry in the month (the monthly)
        label = f"{row['expiry_date']:%d %b %Y}  (T = {row['T']:.2f}, ATM {row['sigma_atm']:.1%})"
        panels[label] = expiry_greeks(row, coefs)
    if panels:
        plot(panels, f"{args.name}: DeltaVD vs Black delta, snapshot {ts:%Y-%m-%d %H:%M}, {group} coefficients",
             args.out)


if __name__ == "__main__":
    main()
