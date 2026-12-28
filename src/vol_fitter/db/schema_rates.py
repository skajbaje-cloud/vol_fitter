"""Rate curve tables (same metadata as schema.py): which LSEG curve each currency uses, its snaps and its schedule."""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Integer, SmallInteger, String, Table, Time, UniqueConstraint

from vol_fitter.db.schema import DOUBLE, metadata

rate_curves = Table(
    "rate_curves",
    metadata,
    Column("curve_id", Integer, primary_key=True, autoincrement=True),
    Column("currency", String(3), nullable=False),
    Column("label", String(64), nullable=False),
    Column("ric_pattern", String(64), nullable=False),        # e.g. USDSROIS{tenor}Z=R
    Column("tenors", String(255), nullable=False),            # comma separated, short to long
    Column("quote_field", String(32), nullable=False),        # live yield, %
    Column("history_field", String(32), nullable=False),      # the same yield in LSEG's daily history
    Column("compounding", String(16), nullable=False),        # annual | continuous
    Column("timezone", String(64), nullable=False),
    Column("days", SmallInteger, nullable=False, default=31), # bitmask Mon=1 .. Sun=64
    Column("enabled", Boolean, nullable=False, default=True),
    Column("is_default", Boolean, nullable=False, default=False),   # the one its currency uses
    Column("created_ts", DateTime),
    UniqueConstraint("currency", "label", name="uq_rate_curves_currency_label"),
)

rate_curve_snaps = Table(
    "rate_curve_snaps",
    metadata,
    Column("snap_id", Integer, primary_key=True, autoincrement=True),
    Column("curve_id", Integer, ForeignKey("rate_curves.curve_id"), nullable=False),
    Column("snap_ts", DateTime, nullable=False),              # same clock as snapshots.snapshot_ts
    Column("value_date", Date),                               # the date LSEG's values are for
    Column("source", String(16), nullable=False),             # live | daily
    Column("origin", String(16), nullable=False),             # manual | schedule | backfill
    Column("status", String(16), nullable=False),             # ok | stale | failed; only ok is ever used
    Column("reason", String(255)),
    UniqueConstraint("curve_id", "snap_ts", "source", name="uq_rate_curve_snaps_curve_ts_source"),
)

rate_curve_points = Table(
    "rate_curve_points",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("snap_id", Integer, ForeignKey("rate_curve_snaps.snap_id"), nullable=False),
    Column("tenor", String(8), nullable=False),
    Column("maturity", Date, nullable=False),
    Column("tenor_years", DOUBLE, nullable=False),            # (maturity - value_date) / 365
    Column("quote", DOUBLE, nullable=False),                  # as LSEG gives it, %
    Column("zero_rate", DOUBLE, nullable=False),              # continuously compounded, decimal
    UniqueConstraint("snap_id", "tenor", name="uq_rate_curve_points_snap_tenor"),
)

rate_curve_slots = Table(
    "rate_curve_slots",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("curve_id", Integer, ForeignKey("rate_curves.curve_id"), nullable=False),
    Column("local_time", Time, nullable=False),               # wall-clock time in rate_curves.timezone
    UniqueConstraint("curve_id", "local_time", name="uq_rate_curve_slots_curve_time"),
)

# As schedule_runs, for curves.
rate_curve_runs = Table(
    "rate_curve_runs",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("curve_id", Integer, ForeignKey("rate_curves.curve_id"), nullable=False),
    Column("scheduled_for_utc", DateTime, nullable=False),
    Column("local_label", String(32)),
    Column("status", String(16), nullable=False),             # queued | skipped_busy | missed | done | failed
    Column("job_id", Integer),
    Column("reason", String(255)),
    Column("created_ts", DateTime),
    # The guard against double-firing: a firing is claimed by inserting this row.
    UniqueConstraint("curve_id", "scheduled_for_utc", name="uq_rate_curve_runs_curve_time"),
)

# The user's discounting spread over the curve. Rows are only ever added: the newest applies_from at or before a snap is in force.
discount_spread_marks = Table(
    "discount_spread_marks",
    metadata,
    Column("mark_id", Integer, primary_key=True, autoincrement=True),
    Column("currency", String(3), nullable=False),
    Column("clearing_house", String(8), nullable=False),
    Column("applies_from", DateTime, nullable=False),         # same clock as snapshots.snapshot_ts
    Column("entered_ts", DateTime, nullable=False),
    Column("note", String(255)),
)

discount_spread_points = Table(
    "discount_spread_points",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("mark_id", Integer, ForeignKey("discount_spread_marks.mark_id"), nullable=False),
    Column("tenor_years", DOUBLE, nullable=False),            # one point = flat
    Column("spread", DOUBLE, nullable=False),                 # over the curve, continuously compounded, decimal
    UniqueConstraint("mark_id", "tenor_years", name="uq_discount_spread_points_mark_tenor"),
)
