"""HTTP contract of contributed dividends and repo (Dividends tab)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class MarkedDivIO(BaseModel):
    ex_date: date
    amount: float = Field(ge=0, le=1e5)
    kind: Literal["announced", "scheduled", "projected", "manual"]
    lseg_ex_date: date | None = None
    lseg_amount: float | None = None
    edited: bool


class CarryMarkIn(BaseModel):
    snapshot_ts: datetime
    curve_snap_id: int                   # what the screen priced on; refused if something newer is in force by now
    discount_mark_id: int
    level: float = Field(gt=0)
    repo: float = Field(ge=-1, le=1)
    started_from: Literal["lseg", "forwards", "rlhf", "mark"]
    dividends: list[MarkedDivIO] = Field(max_length=200)
    note: str = Field("", max_length=255)


class CarryMarkOut(BaseModel):
    mark_id: int
    snapshot_ts: datetime
    market_ts: datetime                  # the snap, New York time
    curve_snap_id: int                   # level was solved on this curve and discounting spread
    discount_mark_id: int
    level: float
    repo: float
    started_from: str
    dividends: list[MarkedDivIO]
    note: str | None
    entered_ts: datetime                 # this machine's clock, as snapshot_ts
    in_force: bool                       # for the snap asked about


class CarryMarkSaved(BaseModel):
    mark_id: int
    warning: str | None                  # the mark is stored, but its copy for training isn't
    marks: list[CarryMarkOut]
