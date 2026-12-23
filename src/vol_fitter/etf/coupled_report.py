"""A coupled run's surface: the rows stored as the name's fit, and the JSON the console's Coupled tab reads."""
from __future__ import annotations

import json

import numpy as np

from vol_fitter.coupling.marginals import model_smile_error
from vol_fitter.etf.surface import fit_smile, implied_vols

ENGINE_NOTES = [
    "Parent paths: coupling run A on its fitted monthlies, each month split into NIG pieces at the fund's dates "
    "(ATM variance linear in business time between monthlies).",
    "Options European and cash-settled, valued at the model's conditional prices; premiums reinvested in the index.",
]
CARRY_NOTES = {
    "implied": "Parent carry from its monthlies' implied forwards and discount factors (it was fitted on them); a "
               "holder of the index earns the discount rate.",
    "div_repo": "Parent carry from its marked discount curve, repo and dividends (it was fitted on them); a holder of "
                "the index earns r + repo, dividends reinvested.",
}
Z_GRID = np.linspace(-2.5, 2.5, 51)


def expected_nav(run, carry, fee: float, d) -> float:
    """The fund's forward NAV at d (index units): today's NAV and less each dividend paid, grown as a holder of the
    index grows less the fee. Options traded at the model's prices don't change it."""
    def grow(a, b):
        return carry.growth(b) / carry.growth(a) * np.exp(-fee * (b - a).days / 365.0)
    return run.nav0 * grow(carry.asof, d) - sum(c * grow(t, d) for t, c in run.payouts if t <= d)


def surface_json(name, strategy, parent, run, nodes, T, paths, carry, monthly, cfg, written: bool, on: dict | None = None):
    """(JSON text, maturity_params rows) for the surface dates of a strategy run.

    on: the coupled name's own snapshot the surface is stored at, when it is on its div repo forward --
    {"snapshot_ts", "spot", "dr", "div_repo_forward": expiry -> F}. Each expiry then also carries the model's forward at that
    spot (its forward ratio times the spot) next to the div repo's."""
    scale = run.scale
    expiries, rows = [], []
    for i, d in enumerate(run.surface):
        j = nodes.index(d)
        t = float(T[j])
        fit = parent.fits[i]
        F, k, vol = implied_vols(run.nav[:, i], t)
        p, rmse = fit_smile(k, vol, t, fit.w)
        fwd_check = F / expected_nav(run, carry, strategy.fee, d) - 1
        _, mkt, mdl = model_smile_error(paths.Y[:, j], monthly[i], cfg, Z_GRID)
        rows.append({"expiry_date": d, "T": t, "forward": F * scale, "discount_factor": carry.discount(d),
                     "sigma_atm": p[0], "skew": p[1], "kappa_put": p[2], "kappa_call": p[3], "smile_w": fit.w,
                     "smile_fit_rmse": rmse / 100})
        expiries.append({"expiry": str(d), "T": t, "w": fit.w, "k": k.tolist(), "vol": vol.tolist(), "params": p,
                         "fit_rmse_pts": rmse, "forward": F * scale, "forward_ratio": F / run.nav0,
                         "forward_check": float(fwd_check), "parent_params": fit.params,
                         "parent_model": [None if not np.isfinite(v) else float(v) for v in mdl],
                         "parent_market": mkt.tolist(),
                         **({"model_forward": on["spot"] * F / run.nav0,
                             "div_repo_forward": on["div_repo_forward"](d)} if on else {})})
    doc = {
        "name": name, "parent": parent.name, "snapshot_ts": parent.snapshot_ts.isoformat(), "written": written,
        "spot": parent.spot, "nav0": run.nav0, "price": run.nav0 * scale, "fee": strategy.fee,
        "n_paths": cfg.n_paths, "n_nodes": len(nodes), "z": Z_GRID.tolist(),
        "assumptions": [a for a in strategy.script_doc.split("\n\n") if a.strip()] + ENGINE_NOTES
        + [CARRY_NOTES[carry.source]]
        + ([f"Pays the fund's {len(run.payouts)} marked dividends going ex by the last expiry, in its price "
            f"{run.price:.2f} (its own snapshot)."] if on else []),
        "start": [{**s, "expiry": str(s["expiry"])} for s in run.start],
        "log": [{**r, "date": str(r["date"])} for r in run.log],
        "expiries": expiries,
        "parent_carry": carry.source,
        "payouts": [{"date": str(d), "cash": c * scale, "index_units": c} for d, c in run.payouts],
        "on_snapshot_ts": on["snapshot_ts"].isoformat() if on else None,
        "on_spot": on["spot"] if on else None,
    }
    return json.dumps(doc, default=float), rows
