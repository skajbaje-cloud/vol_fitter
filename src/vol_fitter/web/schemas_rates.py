"""Request/response models for the Rates tab."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

from vol_fitter import config
from vol_fitter.web.schemas_schedule import Day, ScheduleRunOut, ScheduleTimes

_FIELD = r"^[A-Za-z][A-Za-z0-9_.]{0,31}$"


class CurveIn(BaseModel):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    label: str = Field(min_length=1, max_length=64)
    ric_pattern: str = Field(min_length=1, max_length=64)
    tenors: list[str] = Field(min_length=2, max_length=60)      # short to long
    quote_field: str = Field("PRIMACT_1", pattern=_FIELD)
    history_field: str = Field("ZERO_YLD1", pattern=_FIELD)
    compounding: Literal["annual", "continuous"] = "annual"
    timezone: str = "America/New_York"
    days: int = Field(31, ge=1, le=127)
    enabled: bool = True
    is_default: bool = True

    @field_validator("label", "ric_pattern")
    @classmethod
    def _trim(cls, v: str) -> str:
        return v.strip()

    @field_validator("ric_pattern")
    @classmethod
    def _has_tenor(cls, v: str) -> str:
        if v.count("{tenor}") != 1:
            raise ValueError("the RIC pattern needs {tenor} once, e.g. USDSROIS{tenor}Z=R")
        return v

    @field_validator("tenors")
    @classmethod
    def _clean_tenors(cls, v: list[str]) -> list[str]:
        out = [t.strip().upper() for t in v if t.strip()]
        if len(set(out)) != len(out):
            raise ValueError("a tenor is listed twice")
        if len(out) < 2 or any(len(t) > 8 or not t.isalnum() for t in out):
            raise ValueError("tenors look like 1M, 1Y, 1Y6M; at least two are needed")
        if len(",".join(out)) > 255:
            raise ValueError("too many tenors")
        return out

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except Exception as exc:
            raise ValueError(f"unknown time zone '{v}'") from exc
        return v


class CurvePointOut(BaseModel):
    tenor: str
    maturity: date
    tenor_years: float
    quote: float                  # %
    zero_rate: float              # continuously compounded, decimal


class CurveSnapOut(BaseModel):
    snap_id: int
    curve_id: int
    snap_ts: datetime             # same clock as option snapshots
    market_ts: datetime           # the same moment in the curve's own time zone
    value_date: date | None
    source: str                   # live | daily
    origin: str                   # manual | schedule | backfill
    status: str                   # ok | stale | failed
    reason: str | None
    n_points: int


class CurveSnapDetailOut(CurveSnapOut):
    points: list[CurvePointOut]


class CurveOut(CurveIn):
    curve_id: int
    name: str
    in_force: CurveSnapOut | None    # the newest usable snap
    sessions_old: int | None         # trading days since its value date


class BackfillIn(BaseModel):
    start: date
    end: date


class RateRunOut(BaseModel):
    curve_id: int
    mode: str
    status: str
    reason: str | None
    n_stored: int
    n_already: int
    snap_id: int | None


class RateScheduleIn(ScheduleTimes):
    pass


class RateScheduleRowOut(BaseModel):
    curve_id: int
    name: str
    timezone: str
    enabled: bool
    days: list[Day]
    times: list[str]                 # "HH:MM", sorted, local to `timezone`
    next_fire_utc: datetime | None
    next_fire_label: str | None
    last_run: ScheduleRunOut | None


class BoxPointOut(BaseModel):
    expiry: date
    tau: float                       # years between settlement dates
    n_strikes: int
    discount_factor: float
    forward: float
    spread: float                    # over the curve, decimal


class BoxOut(BaseModel):
    name: str
    currency: str
    snapshot_ts: datetime
    market_ts: datetime
    curve_snap_id: int
    curve_market_ts: datetime
    curve_source: str
    suggested: float | None          # middle of the longer expiries; the user decides
    points: list[BoxPointOut]


class SpreadPoint(BaseModel):
    tenor_years: float = Field(gt=0, le=50)
    spread: float = Field(ge=-0.05, le=0.05)      # decimal; 0.0043 = 43bp


class SpreadMarkIn(BaseModel):
    applies_from: date               # from the start of that day, in the curve's time zone
    points: list[SpreadPoint] = Field(min_length=1, max_length=20)
    clearing_house: str = Field(config.DEFAULT_CLEARING_HOUSE, pattern=r"^[A-Z]{2,8}$")
    note: str | None = Field(None, max_length=255)


class SpreadMarkOut(BaseModel):
    mark_id: int
    currency: str
    clearing_house: str
    applies_from: datetime           # curve's time zone
    entered_ts: datetime
    note: str | None
    points: list[SpreadPoint]
    in_force: bool
