"""Plain data holders for the single-row tables (names, snapshots).

The bulk tables (raw_quotes, maturity_params, master_params) are written
and read as pandas DataFrames directly in repository.py — a dataclass per
row would just be overhead for tables with thousands of rows per snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class NameRecord:
    name: str
    chain_ric: str | None = None
    display_name: str | None = None
    active: bool = True
    group_name: str | None = None
    expiry_filter: str = "all"  # "all" | "monthly"
    timezone: str | None = None  # IANA zone for scheduled snap times
    parent_name: str | None = None  # coupled to this name: surface from its fit via the strategy script
    currency: str | None = None  # ISO code; picks the discount curve for a div repo forward
    forward_source: str | None = None  # what its fits use: None/"implied" (put-call parity) | "div_repo"
    exercise_style: str | None = None  # "A" | "E" from LSEG; set by set_exercise_style, ignored on insert
    force_european: bool = True  # fits price every option as European; False = by exercise_style
    name_id: int | None = None  # set when read back from the database, ignored on insert


@dataclass(frozen=True)
class SnapshotRecord:
    name_id: int
    snapshot_ts: datetime
    spot: float | None = None
    universe_size: int | None = None
    window_size: int | None = None
    snap_duration_sec: float | None = None
    status: str = "ok"
