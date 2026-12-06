"""Phase 0 probe: can IBKR stand in for LSEG, venue by venue? Nothing is written to the database.

For each name, takes the same snapshot through IBKR and through LSEG (SnapshotService,
the code a real run uses) and prints one row per name: listing size, window size,
share of the window quoted on both sides, batches and time taken, carry snap size, how
many (expiry, strike, call/put) the two sources share, and the median mid difference
on those as a share of the LSEG mid. IBKR delayed data lags by ~15-20 min, so mid
differences include that much market move.

Needs IB Gateway/TWS running with the API enabled (see VOL_FITTER_IB_* in .env.example),
and Workspace signed in for the LSEG side.

    python scripts/ib_probe.py                       # one name per venue
    python scripts/ib_probe.py AAPL.OQ .HSI --no-lseg
    python scripts/ib_probe.py --out probe.csv
"""
from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd

from vol_fitter.snapshot.ib_mapping import suggest_ib_contract
from vol_fitter.snapshot.snapshot_service import SnapshotService
from vol_fitter.snapshot.sources.base import NameSpec
from vol_fitter.snapshot.sources.ibkr import IbkrSource
from vol_fitter.snapshot.sources.lseg import LsegSource
from vol_fitter.snapshot.universe_cache import UniverseCache

# One per venue we snap: OPRA stock, OPRA ETF, Nasdaq index, HKFE stock, HKFE index, OSE, Eurex, KRX.
DEFAULT = {"AAPL.OQ": ("0#AAPL*.U", "America/New_York"), "XLK.P": ("0#XLK*.U", "America/New_York"),
           ".NDX": ("0#NDX*.U", "America/New_York"), "0700.HK": ("0#0700*.HK", "Asia/Hong_Kong"),
           ".HSI": ("0#HSI*.HF", "Asia/Hong_Kong"), ".N225": ("0#JNI*.OS", "Asia/Tokyo"),
           ".STOXX50E": ("0#STXE*.EX", "Europe/Berlin"), ".KS200": ("0#KS200*.KS", "Asia/Seoul")}


def _snap(source, spec: NameSpec) -> tuple[dict, pd.DataFrame | None]:
    t0 = time.time()
    try:
        result = SnapshotService(source, UniverseCache(source, spec), spec, timezone=spec.timezone).snap()
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:160], "sec": round(time.time() - t0, 1)}, None
    m = result.meta
    row = {"universe": m.universe_size, "window": m.window_size, "two_sided": round(m.two_sided_share or 0, 3),
           "batches": len(result.batches), "carry": len(result.carry), "delay_min": m.quote_delay_sec // 60,
           "spot": m.spot, "sec": round(time.time() - t0, 1),
           "spread_sec": (result.batches[-1].wall_ts - result.batches[0].wall_ts).total_seconds()}
    return row, result.quotes


def _compare(ib: pd.DataFrame | None, ls: pd.DataFrame | None) -> dict:
    if ib is None or ls is None:
        return {}
    key = ["expiry_date", "strike", "is_call"]
    both = ib.merge(ls, on=key, suffixes=("_ib", "_ls"))
    mid_ib, mid_ls = 0.5 * (both["bid_ib"] + both["ask_ib"]), 0.5 * (both["bid_ls"] + both["ask_ls"])
    rel = ((mid_ib - mid_ls).abs() / mid_ls).replace([np.inf, -np.inf], np.nan).dropna()
    return {"shared": len(both), "ib_only_expiries": len(set(ib["expiry_date"]) - set(ls["expiry_date"])),
            "ls_only_expiries": len(set(ls["expiry_date"]) - set(ib["expiry_date"])),
            "median_mid_diff": round(float(rel.median()), 4) if len(rel) else None}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("names", nargs="*", help="RICs (default: one per venue); unknown ones need --chain")
    p.add_argument("--no-lseg", action="store_true", help="IBKR only, no comparison")
    p.add_argument("--out", help="also write the table to this CSV")
    args = p.parse_args()
    names = args.names or list(DEFAULT)

    rows = []
    with IbkrSource() as ib:
        lseg = None if args.no_lseg else LsegSource().__enter__()
        try:
            for ric in names:
                chain, tz = DEFAULT.get(ric, (None, None))
                spec = NameSpec(name=ric, chain_ric=chain, timezone=tz, ib_contract=suggest_ib_contract(ric))
                ib_row, ib_q = _snap(ib, spec) if spec.ib_contract else ({"error": "no IBKR mapping"}, None)
                ls_row, ls_q = _snap(lseg, spec) if lseg and chain else ({}, None)
                row = {"name": ric, **{f"ib_{k}": v for k, v in ib_row.items()},
                       **{f"ls_{k}": v for k, v in ls_row.items()}, **_compare(ib_q, ls_q)}
                rows.append(row)
                print(row, flush=True)
        finally:
            if lseg:
                lseg.__exit__(None, None, None)
    table = pd.DataFrame(rows)
    with pd.option_context("display.width", 250, "display.max_columns", 40):
        print(table.to_string(index=False))
    if args.out:
        table.to_csv(args.out, index=False)


if __name__ == "__main__":
    main()
