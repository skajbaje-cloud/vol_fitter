"""Dividends and repo contributed from the Dividends tab. Rows are only ever added; the div repo tables are separate.

A contribution depends on no curve, spread or stock level. It applies from the name's newest snap when it was entered, so
in force for a snap is the mark with the newest snapshot_ts at or before it, the last entered on a tie.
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
    Column("snapshot_ts", DateTime, nullable=False),           # applies from here on; the day it was entered, for a name with no snaps
    # What marks entered in December 2026 were checked on. Nothing reads or fills these three now.
    Column("curve_snap_id", Integer, ForeignKey("rate_curve_snaps.snap_id")),
    Column("discount_mark_id", Integer, ForeignKey("discount_spread_marks.mark_id")),
    Column("level", DOUBLE),
    Column("repo", DOUBLE, nullable=False),                    # over the rate curve, continuously compounded, decimal
    Column("started_from", String(16), nullable=False),        # lseg | forwards | rlhf | mark | manual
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
