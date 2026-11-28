"""Fit queries over the `<db>_test` database."""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from vol_fitter.db.models import NameRecord, SnapshotRecord

TS = datetime(2027, 5, 3, 10, 0, 0)       # a window no other test writes to


def test_marks_skip_soft_deleted_names(repo):
    ids = {}
    for name in ("MARK.KEEP", "MARK.GONE"):
        ids[name] = repo.get_or_create_name_id(NameRecord(name=name, chain_ric=f"0#{name}*", group_name="Marks"))
        repo.upsert_snapshot(SnapshotRecord(name_id=ids[name], snapshot_ts=TS, spot=100.0))
        repo.upsert_maturity_params(pd.DataFrame([{
            "name_id": ids[name], "snapshot_ts": TS, "expiry_date": date(2027, 8, 20), "T": 0.3, "forward": 100.0,
            "discount_factor": 1.0, "sigma_atm": 0.2, "skew": 0.03, "kappa_put": 0.03, "kappa_call": 0.01,
            "fit_status": "ok", "pct_inside": 1.0,
        }]))
    before = datetime(2027, 5, 4)
    assert set(repo.fetch_marks(before, 2)["name_id"]) >= set(ids.values())
    repo.delete_name("MARK.GONE")
    names = set(repo.fetch_marks(before, 2)["name_id"])
    assert ids["MARK.KEEP"] in names and ids["MARK.GONE"] not in names
