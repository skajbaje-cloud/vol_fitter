"""A coupled run's surface: the rows stored as the fund's fit, and the JSON the console's Coupled tab reads."""
from __future__ import annotations

import json

import numpy as np

from vol_fitter.coupling.marginals import model_smile_error
from vol_fitter.etf import book
from vol_fitter.etf.grid import ONE_MONTH
from vol_fitter.etf.surface import fit_smile, implied_vols

Z_GRID = np.linspace(-2.5, 2.5, 51)


def _notes(x, run) -> list[str]:
    parent, fund = x.parent.name, x.rec.name
    either_side = [f.expiry for f in x.fits if f.T <= ONE_MONTH][-1:] + [f.expiry for f in x.fits if f.T > ONE_MONTH][:1]
    return [
        f"Starts from the {x.close_date} close of both: {parent} {x.parent_close:.2f}, {fund} {x.fund_close:.2f}. {parent}'s "
        "smiles are used as fitted; only its spot, forwards and time to expiry are the close's.",
        f"{parent} and {fund} are carried on the dividends and repo contributed for each, over SOFR and the marked "
        "discounting spread. A holder of the parent earns SOFR plus its repo, dividends reinvested.",
        f"{fund} pays its {len(run.payouts)} contributed dividends going ex by the last expiry.",
        "Parent paths: coupling run A on its fitted monthlies, each month split into NIG pieces at the fund's dates "
        "(ATM variance linear in business time between monthlies).",
        f"Every month's move has one shape (skew and kurtosis), {parent}'s one month from the start, read from its "
        f"{' and '.join(map(str, either_side))} smile{'s' * (len(either_side) > 1)}.",
        "Options European and cash-settled, valued at the model's conditional prices; premiums reinvested in the parent.",
    ]


def surface_json(x, run, T, paths, monthly, cfg, written: bool, stored_ts):
    """(JSON text, maturity_params rows) for the surface dates of a run on `x` (orchestration.models.CoupledInputs)."""
    scale, carry, fee = run.scale, x.parent_carry, x.strategy.fee
    expiries, rows = [], []
    for i, d in enumerate(run.surface):
        j = x.nodes.index(d)
        t, fit = float(T[j]), x.fits[i]
        F, k, vol = implied_vols(run.nav[:, i], t)
        p, rmse = fit_smile(k, vol, t, fit.w)
        expected = book.expected_nav(run.nav0, run.payouts, carry, fee, d, ex_today=True)
        _, _, mdl = model_smile_error(paths.Y[:, j], monthly[i], cfg, Z_GRID)
        rows.append({"expiry_date": d, "T": t, "sigma_atm": p[0], "skew": p[1], "kappa_put": p[2], "kappa_call": p[3],
                     "smile_w": fit.w, "smile_fit_rmse": rmse / 100})
        expiries.append({"expiry": str(d), "T": t, "w": fit.w, "k": k.tolist(), "vol": vol.tolist(), "params": p,
                         "fit_rmse_pts": rmse, "forward": F * scale, "forward_check": float(F / expected - 1),
                         "marked_forward": x.fund_carry.forward(d), "parent_params": fit.params,
                         "parent_model": [None if not np.isfinite(v) else float(v) for v in mdl]})
    doc = {
        "name": x.rec.name, "parent": x.parent.name, "snapshot_ts": x.parent_ts.isoformat(), "written": written,
        "close_date": str(x.close_date), "stored_ts": stored_ts.isoformat(), "spot": x.parent_close,
        "nav0": run.nav0, "price": x.fund_close, "fee": fee, "n_paths": cfg.n_paths, "n_nodes": len(x.nodes),
        "z": Z_GRID.tolist(),
        "assumptions": [a for a in x.strategy.script_doc.split("\n\n") if a.strip()] + _notes(x, run),
        "start": [{**s, "expiry": str(s["expiry"])} for s in run.start],
        "log": [{**r, "date": str(r["date"])} for r in run.log],
        "payouts": [{"date": str(d), "cash": c * scale, "index_units": c} for d, c in run.payouts],
        "marks": {"parent": x.parent_carry.mark.mark_id, "fund": x.fund_carry.mark.mark_id},
        "expiries": expiries,
    }
    return json.dumps(doc, default=float), rows
