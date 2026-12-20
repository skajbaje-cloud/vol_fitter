"""GPIQ test run: NDX paths on the fund's trading grid -> GPIQ NAV paths -> GPIQ European vol surface.

Test-run assumptions (to be replaced by the real fund data later; docs/plans/gpiq_surface_plan.md):
  QQQ proxied by NDX; GPIQ pays no distributions; European options; fee 0.29%/yr.
  Starting ladder (strike % of today's spot, notional % of the index holding) as in STARTING_LADDER.
  At each expiry the tranche rolls into a call 28 days out, struck at 100% of spot then, same weight.
  NDX paths: coupling run A fitted to the monthlies (lambda 0.35), each month split at the grid dates into NIG
  pieces in proportion to business time (ATM variance linear in T between the monthlies, as interpolation would).
Reads vol_fitter's database (no writes). Output in out/gpiq/<snapshot>_test/.

Usage:
    python scripts/gpiq_test_run.py                      # fit the chain, then the fund
    python scripts/gpiq_test_run.py --reuse-chain        # reuse the saved chain (fund + surface only)
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from coupling_study import _PARAMS, load_db  # noqa: E402
from vol_fitter.coupling import CouplingConfig, calibrate, marginal_from_smile, steps_table  # noqa: E402
from vol_fitter.coupling.marginals import model_smile_error  # noqa: E402
from vol_fitter.etf.paths import ForwardSim, MonthLaws, schedule, simulate  # noqa: E402
from vol_fitter.etf.grid import Carry, MonthlyFit, interpolate_params  # noqa: E402
from vol_fitter.etf.nav import Fund, FundRules, Tranche, grid_dates  # noqa: E402
from vol_fitter.etf.surface import fit_smile, implied_vols  # noqa: E402
from vol_fitter.pricing.business_time import calendar_code, sessions_between, sessions_per_year, year_fraction  # noqa: E402

SNAPSHOT = "2026-12-19 04:15:11"
STARTING_LADDER = [                     # (notional weight, strike / spot today, expiry)
    Tranche(0.0461, 1.00, date(2027, 1, 22)),
    Tranche(0.0545, 0.95, date(2027, 1, 15)),
    Tranche(0.0485, 0.97, date(2027, 1, 8)),
    Tranche(0.0820, 0.98, date(2026, 12, 28)),
]
N_SURFACE = 6                           # GPIQ expiries = the first six NDX monthlies
LAM_MONTH = 0.35
OUT_ROOT = Path(__file__).resolve().parents[1] / "out" / "gpiq"
ASSUMPTIONS = [
    "Test run with stand-in inputs, not the fund's actual holdings.",
    "Starting ladder (notional as % of the index holding, strike as % of today's spot): 4.61% @ 100% to 2027-01-22, "
    "5.45% @ 95% to 2027-01-15, 4.85% @ 97% to 2027-01-08, 8.20% @ 98% to 2026-12-28.",
    "Each call rolls at its expiry into a call 28 days out, struck at 100% of spot then, same weight.",
    "QQQ proxied by NDX (dividends reinvested at the yield implied by the forwards); no GPIQ distributions; fee 0.29%; "
    "European options.",
    "NDX paths: coupling run A fitted to the monthlies, each month split into NIG pieces at the fund's dates "
    "(ATM variance linear in business time between monthlies).",
]


def spot_of(name: str, ts) -> float:
    import sqlalchemy as sa
    from vol_fitter.db.engine import build_engine
    from vol_fitter.db.repository import VolFitterRepository
    eng = build_engine()
    rec = VolFitterRepository(eng).get_name(name)
    with eng.connect() as c:
        return float(c.execute(sa.text("select spot from snapshots where name_id = :n and snapshot_ts = :t"),
                               {"n": rec.name_id, "t": str(ts)}).scalar_one())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse-chain", action="store_true")
    ap.add_argument("--paths", type=int, default=200_000)
    ap.add_argument("--allow-binding", action="store_true", help="diagnostics: accept fits where a guard binds")
    ap.add_argument("--chain-only", action="store_true")
    args = ap.parse_args()
    cfg = CouplingConfig(n_paths=args.paths, lam=LAM_MONTH, mgf_bind_margin=None if args.allow_binding else 0.01)
    rules = FundRules()

    snap, rows = load_db(".NDX", SNAPSHOT, 8, cfg)
    asof, tz = snap.date(), "America/New_York"
    fits = [MonthlyFit(r.expiry_date, float(r.T), float(r.forward), float(r.discount_factor),
                       tuple(float(getattr(r, p)) for p in _PARAMS), float(r.smile_w)) for r in rows.itertuples()]
    check = year_fraction(asof, [f.expiry for f in fits], tz)
    assert np.allclose(check, [f.T for f in fits], atol=1e-6), (check, [f.T for f in fits])
    spot = spot_of(".NDX", snap)
    carry = Carry.of(asof, spot, fits)
    surface = [f.expiry for f in fits[:N_SURFACE]]
    nodes = grid_dates(STARTING_LADDER, rules, surface)
    fits = [f for f in fits if f.expiry <= min(x.expiry for x in fits if x.expiry >= nodes[-1])]
    out = OUT_ROOT / f"NDX_{snap:%Y%m%d_%H%M%S}_test"
    out.mkdir(parents=True, exist_ok=True)

    code = calendar_code(tz)
    month_sessions = [int(x) for x in sessions_between(code, asof, [f.expiry for f in fits])]
    node_sessions = [int(x) for x in sessions_between(code, asof, nodes)]
    T = np.array(node_sessions) / sessions_per_year(code)
    pieces = schedule(month_sessions, node_sessions)
    monthly = [marginal_from_smile(f.params, f.T, f.forward, f.w, f.expiry, cfg) for f in fits]

    chain_file = out / "chain.pkl"
    if args.reuse_chain and chain_file.exists():
        res_chain = pickle.loads(chain_file.read_bytes())
        print("reused chain", chain_file)
    else:
        t0 = time.time()
        res_chain = calibrate(monthly, cfg)
        print(f"monthly chain (run A, {len(monthly)} expiries) fitted in {time.time() - t0:.0f}s")
        chain_file.write_bytes(pickle.dumps(res_chain))
    print(steps_table(res_chain)[["step", "expiry", "T", "mkt_atm_vol", "cond_atm_vol", "c", "vol_rmse_pts",
                                  "vol_max_pts", "status"]].to_string(float_format=lambda v: f"{v:.4f}"))
    laws = MonthLaws(res_chain.steps, res_chain.shape, res_chain.shape_loc[1], res_chain.lam)
    t0 = time.time()
    paths = simulate(pieces, laws, len(nodes), cfg.n_paths, seed=cfg.seed + 1)
    print(f"grid paths: {len(pieces)} pieces, {time.time() - t0:.0f}s")

    diag = []                                   # the grid paths against the market at every node
    for j, (d, t) in enumerate(zip(nodes, T)):
        p, w = interpolate_params(fits, float(t))
        mg = marginal_from_smile(p, float(t), carry.forward(d), w, d, cfg)
        _, mkt, mdl = model_smile_error(paths.Y[:, j], mg, cfg)
        err = 100 * (mdl - mkt)
        diag.append({"node": d, "T": t, "monthly": any(f.expiry == d for f in fits), "atm_input": p[0],
                     "atm_model": float(mdl[len(mdl) // 2]), "vol_rmse_pts": float(np.sqrt(np.nanmean(err ** 2))),
                     "vol_max_pts": float(np.nanmax(np.abs(err))), "mart_gap": float(np.mean(np.exp(paths.Y[:, j])) - 1)})
    diag_df = pd.DataFrame(diag)
    diag_df.to_csv(out / "ndx_grid_check.csv", index=False)
    print(diag_df.to_string(float_format=lambda v: f"{v:.4f}"))
    if args.chain_only:
        return

    sim = ForwardSim(pieces, laws)
    t0 = time.time()
    res = Fund(nodes, paths, carry, sim).run(STARTING_LADDER, rules, surface)
    print(f"fund: {time.time() - t0:.0f}s; NAV0 = {res.nav0:.2f} (spot {spot:.2f}), marks0 % spot {np.round(np.array(res.marks0) * 100, 3)}")
    pd.DataFrame(res.log).to_csv(out / "fund_log.csv", index=False)
    print(pd.DataFrame(res.log).to_string(float_format=lambda v: f"{v:.4f}"))
    Y = paths.Y

    zg = np.linspace(-2.5, 2.5, 51)
    rows_out, params_out, grid_out = [], [], []
    for i, d in enumerate(surface):
        j = nodes.index(d)
        t = float(T[j])
        f_ndx = next(f for f in fits if f.expiry == d)
        navT = res.nav[:, i]
        F, k, vol = implied_vols(navT, t)
        p, rmse = fit_smile(k, vol, t, f_ndx.w)
        cal_T = (d - asof).days / 365.0
        fwd_model = res.nav0 * np.exp(-rules.fee * cal_T) / carry.discount(d)
        _, mkt, mdl = model_smile_error(Y[:, j], monthly[next(i for i, f in enumerate(fits) if f.expiry == d)], cfg, zg)
        rows_out.append({"expiry": d, "T": t, "gpiq_forward_ratio": F / res.nav0, "forward_check": F / fwd_model - 1,
                         "gpiq_atm": p[0], "gpiq_skew": p[1], "gpiq_kappa_put": p[2], "gpiq_kappa_call": p[3],
                         "gpiq_fit_rmse_pts": rmse, "ndx_atm": f_ndx.params[0], "ndx_skew": f_ndx.params[1],
                         "ndx_kappa_put": f_ndx.params[2], "ndx_kappa_call": f_ndx.params[3],
                         "ndx_model_rmse_pts": float(100 * np.sqrt(np.mean((mdl - mkt) ** 2)))})
        for kk, vv in zip(k, vol):
            grid_out.append({"expiry": d, "T": t, "k": kk, "vol": vv})
        params_out.append({"expiry": str(d), "T": t, "k": k.tolist(), "vol": vol.tolist(), "params": p, "w": f_ndx.w,
                           "ndx_params": f_ndx.params, "ndx_model": mdl.tolist(), "ndx_market": mkt.tolist()})
    summ = pd.DataFrame(rows_out)
    summ.to_csv(out / "gpiq_surface_params.csv", index=False)
    pd.DataFrame(grid_out).to_csv(out / "gpiq_implied_vols.csv", index=False)
    (out / "gpiq_surface.json").write_text(json.dumps({"nav0": res.nav0, "spot": spot, "expiries": params_out,
                                                        "z": zg.tolist(), "assumptions": ASSUMPTIONS}, default=str))
    print(summ.to_string(float_format=lambda v: f"{v:.4f}"))
    print("written", out)


if __name__ == "__main__":
    main()
