"""Fill carry_quotes / carry_maturities for snapshots taken before the carry snap existed.

Old LSEG snapshots came from one request, so their quotes are already simultaneous:
the carry snap is cut out of raw_quotes with the same strike rule a live run uses
(snapshot/carry_snap.py, against the stored spot), and forwards use the stored DFs.
Skips snapshots that already have carry rows. Dry run unless --write.

    python scripts/backfill_carry.py                    # count what would be written
    python scripts/backfill_carry.py --write
    python scripts/backfill_carry.py --name .HSI --since 2026-11-01 --write
"""
from __future__ import annotations

import argparse

import pandas as pd
from sqlalchemy import select

from vol_fitter import config
from vol_fitter.db import schema
from vol_fitter.db.engine import build_engine
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.pricing.carry_forward import fit_carry_forwards
from vol_fitter.snapshot.carry_snap import pick_carry

_QUOTE_COLS = [c.name for c in schema.carry_quotes.columns if c.name != "id"]
_MAT_COLS = [c.name for c in schema.carry_maturities.columns if c.name != "id"]


def _todo(repo: VolFitterRepository, name: str | None, since: str | None) -> pd.DataFrame:
    s, n, cm = schema.snapshots, schema.names, schema.carry_maturities
    done = select(cm.c.name_id, cm.c.snapshot_ts).distinct().subquery()
    q = (select(s.c.name_id, s.c.snapshot_ts, s.c.spot, n.c.name).join(n, n.c.name_id == s.c.name_id)
         .outerjoin(done, (done.c.name_id == s.c.name_id) & (done.c.snapshot_ts == s.c.snapshot_ts))
         .where(done.c.name_id.is_(None), s.c.spot.isnot(None), n.c.deleted_ts.is_(None))
         .order_by(s.c.snapshot_ts))
    if name:
        q = q.where(n.c.name == name)
    if since:
        q = q.where(s.c.snapshot_ts >= pd.Timestamp(since).to_pydatetime())
    return pd.read_sql(q, repo.engine)


def backfill_one(repo: VolFitterRepository, name_id: int, ts, spot: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    quotes = repo.fetch_quotes(name_id, ts)
    if quotes.empty:
        return quotes, quotes
    universe = quotes.rename(columns={"instrument": "Instrument", "strike": "STRIKE_PRC", "expiry_date": "EXPIR_DATE"})
    rows = pick_carry(universe, spot, config.CARRY_SNAP_OPTIONS)
    carry = quotes[quotes["instrument"].isin(rows["Instrument"])].copy()
    mats = repo.fetch_maturity_params(name_id, ts)
    dfs = dict(zip(mats["expiry_date"], mats["discount_factor"]))
    fwd = fit_carry_forwards(carry, dfs)
    fwd["name_id"], fwd["snapshot_ts"], fwd["spot"] = name_id, ts, spot
    return carry, fwd


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name")
    p.add_argument("--since", help="only snapshots on or after this date")
    p.add_argument("--write", action="store_true", help="write the rows (default: count only)")
    args = p.parse_args()
    repo = VolFitterRepository(build_engine())
    todo = _todo(repo, args.name, args.since)
    print(f"{len(todo)} snapshots without carry rows")
    n_q = n_m = 0
    for r in todo.itertuples():
        carry, fwd = backfill_one(repo, int(r.name_id), r.snapshot_ts, float(r.spot))
        n_q, n_m = n_q + len(carry), n_m + len(fwd)
        if args.write and len(fwd):
            repo.insert_carry_quotes(carry.reindex(columns=_QUOTE_COLS))
            repo.upsert_carry_maturities(fwd.reindex(columns=_MAT_COLS))
    print(f"{'wrote' if args.write else 'would write'} {n_q} carry quotes and {n_m} carry forwards")


if __name__ == "__main__":
    main()
