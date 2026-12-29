"""Dividends and repo contributed from the Dividends tab. Rows are only ever added; the div repo tables are separate.

In force for a snap: the mark made on the newest snap at or before it, the last entered on a tie. Dividends and repo
carry over to later snaps; `level` belongs to the mark's own snap and is solved again on others.
"""
from __future__ import annotations

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Index, Integer, String, Table

from vol_fitter.db import schema_rates  # noqa: F401  (the tables these refer to)
from vol_fitter.db.schema import DOUBLE, metadata

carry_marks = Table(
    "carry_marks",
    metadata,
    Column("mark_id", Integer, primary_key=True, autoincrement=True),
    Column("name_id", Integer, ForeignKey("names.name_id"), nullable=False),
    Column("snapshot_ts", DateTime, nullable=False),           # the snap it was judged on
    Column("curve_snap_id", Integer, ForeignKey("rate_curve_snaps.snap_id"), nullable=False),
    Column("discount_mark_id", Integer, ForeignKey("discount_spread_marks.mark_id"), nullable=False),
    Column("level", DOUBLE, nullable=False),                   # starting stock level on that snap, solved from forwards
    Column("repo", DOUBLE, nullable=False),                    # over the rate curve, continuously compounded, decimal
    Column("started_from", String(16), nullable=False),        # lseg | forwards | rlhf | mark
    Column("entered_ts", DateTime, nullable=False),
    Column("note", String(255)),
    Index("ix_carry_marks_name_snap", "name_id", "snapshot_ts"),
)

carry_mark_divs = Table(
    "carry_mark_divs",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("mark_id", Integer, ForeignKey("carry_marks.mark_id"), nullable=False),
    Column("ex_date", Date, nullable=False),
    Column("amount", DOUBLE, nullable=False),                  # 0: the user struck out a dividend LSEG's schedule has
    Column("kind", String(16), nullable=False),                # announced | scheduled | projected | manual
    Column("lseg_ex_date", Date),                              # what LSEG's schedule said; NULL for one the user added
    Column("lseg_amount", DOUBLE),
    Column("edited", Boolean, nullable=False),                 # moved away from the curve it was started from
)
