"""What the Coupled tab reads and sends: the funds and what each run starts from, strategy scripts, and runs' surfaces."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from vol_fitter.web.routes_reports import ReportOut, SmileCurve


class HeldCall(BaseModel):
    weight: float                    # notional over the stock holding, - short
    strike: float                    # in the parent's dollars
    expiry: date
    live: bool | None                # False: expired by the close, not simulated; None: no close yet


class ParentMonthOut(BaseModel):
    expiry: date
    status: str | None               # the fitter's verdict: ok | failed; None: not fitted
    inside: float | None             # share of quotes inside bid-ask
    miss: float | None               # RMS distance from the quotes' mid vols, between 5 and 95 delta
    problem: str | None              # why it can't be used
    used: bool                       # the run simulates on it


class CoupledOut(BaseModel):
    name: str
    parent_name: str
    script: str                      # file name under strategies/
    has_script: bool
    last_session: date | None        # the newest session whose close is out
    close_date: date | None          # the last one both names have a stored close for: a run starts there
    fund_close: float | None
    parent_close: float | None
    parent_ts: datetime | None       # the parent fit a run is coupled to
    parent_fits: list[datetime]      # the ones to pick from, newest first
    months: list[ParentMonthOut]
    book_date: date | None
    calls: list[HeldCall]
    next_sale: date | None           # the first one simulated
    holds: list[str]                 # why it can't run; empty: it can
    notes: list[str]
    runs: list[ReportOut]            # newest first


class ScriptOut(BaseModel):
    name: str
    path: str
    exists: bool
    source: str                      # the file, or a template when there is none yet
    editable: bool                   # False when the request came through a tunnel


class ScriptIn(BaseModel):
    source: str = Field(max_length=200_000)


class CoupledRunRequest(BaseModel):
    mode: Literal["preview", "latest"] = "preview"   # preview writes files only; latest also stores the fund's fit
    parent_ts: datetime | None = None                # the parent fit to couple to (None: its newest)


class StartCall(BaseModel):
    units: float
    strike: float
    strike_pct: float
    expiry: str
    value_pct: float                 # per share, % of the parent's spot (negative for a short)


class Payout(BaseModel):
    date: str
    cash: float                      # per share, in the fund's price
    index_units: float


class CoupledExpiry(BaseModel):
    expiry: str
    T: float
    w: float
    params: list[float]              # the coupled name's smile, fitted to the simulated prices
    parent_params: list[float]       # the parent's fit at the same expiry
    fit_rmse_pts: float
    forward: float                   # the model's, in the fund's price
    forward_check: float             # E[NAV_T] against the expected NAV, minus 1 (0 up to simulation noise)
    marked_forward: float | None = None      # from the fund's contributed dividends and repo: what is stored
    points: SmileCurve
    curve: SmileCurve
    parent_curve: SmileCurve
    parent_model: SmileCurve | None


class CoupledSurface(BaseModel):
    name: str
    parent: str
    run: str
    snapshot_ts: datetime            # the parent fit's
    close_date: date | None = None   # None: a run from before runs started at the close
    stored_ts: datetime | None = None        # the snapshot the surface is stored at
    written: bool                    # stored as the name's fit (False: a preview)
    spot: float                      # the parent's
    nav0: float                      # in parent units
    price: float                     # the fund's
    fee: float
    n_paths: int
    n_nodes: int
    assumptions: list[str]
    start: list[StartCall]
    log: list[dict]
    expiries: list[CoupledExpiry]
    payouts: list[Payout] = []       # the fund's contributed dividends the model paid
