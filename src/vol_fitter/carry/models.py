"""Contributed dividends and repo. No logic here."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class MarkedDiv:
    ex_date: date
    amount: float
    kind: str                         # announced | scheduled | projected | manual
    lseg_ex_date: date | None
    lseg_amount: float | None
    edited: bool


@dataclass(frozen=True)
class CarryMark:
    name_id: int
    snapshot_ts: datetime
    curve_snap_id: int
    discount_mark_id: int
    level: float
    repo: float
    started_from: str                 # lseg | forwards | rlhf | mark
    divs: tuple[MarkedDiv, ...]
    note: str | None = None
    entered_ts: datetime | None = None
    mark_id: int | None = None
