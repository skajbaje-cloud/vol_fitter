"""Smile-dynamics coefficients: the current marks, a trial estimate over any window, and saving one as the mark.

scripts/estimate_dynamics.py does the same estimate from the command line.
"""
from __future__ import annotations

import math
from datetime import datetime

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from vol_fitter import config
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.dynamics import DynamicsCoefs
from vol_fitter.orchestration.dynamics_run import run_dynamics_estimate, to_rows
from vol_fitter.web.deps import get_repo

router = APIRouter(prefix="/api/dynamics", tags=["dynamics"])


class DynamicsRow(BaseModel):
    """One group's coefficients. A pruned coefficient is 0 with se None."""
    group_name: str                  # "ALL" = pooled fallback for groups without their own row
    lam_a: float
    lam_a_se: float | None
    del_a: float
    del_a_se: float | None
    lam_s: float
    lam_s_se: float | None
    nu_c: float
    nu_c_se: float | None
    nu_p: float
    nu_p_se: float | None
    n_changes: int | None
    n_names: int | None
    n_clusters: int | None = None
    window_start: datetime | None
    window_end: datetime | None
    smile_w: float | None
    p_max: float | None


class DynamicsOut(DynamicsRow):
    created_ts: datetime             # when it was saved; the newest row per group is the current mark


class EstimateIn(BaseModel):
    start: datetime | None = None    # first snapshot to use (None: all history)
    end: datetime | None = None      # last snapshot to use, inclusive (None: latest)
    p_max: float = Field(0.01, gt=0, lt=1)


class SaveIn(BaseModel):
    rows: list[DynamicsRow] = Field(min_length=1)


def _clean(v):
    """pandas NaN / NaT / numpy scalars -> JSON-able values (NaT has to_pydatetime too, so test for it first)."""
    if v is None or v is pd.NaT or (isinstance(v, float) and math.isnan(v)):
        return None
    if hasattr(v, "to_pydatetime"):
        return v.to_pydatetime()
    return v.item() if hasattr(v, "item") else v


def _out(df: pd.DataFrame, model: type[BaseModel]) -> list:
    return [model(**{k: _clean(r.get(k)) for k in model.model_fields}) for r in df.to_dict("records")]


@router.get("", response_model=list[DynamicsOut])
def current_dynamics(repo: VolFitterRepository = Depends(get_repo)) -> list[DynamicsOut]:
    return _out(repo.fetch_current_dynamics(), DynamicsOut)


@router.post("/estimate", response_model=list[DynamicsRow])
def estimate_dynamics(body: EstimateIn, repo: VolFitterRepository = Depends(get_repo)) -> list[DynamicsRow]:
    """Trial run over [start, end] on fits at today's sigmoid width; nothing is stored. Takes ~20 s on all history."""
    if body.start and body.end and body.start > body.end:
        raise HTTPException(422, "start is after end")
    w = config.SMILE_SIGMOID_W
    estimates = run_dynamics_estimate(repo, body.start, body.end, w, body.p_max, write=False)
    return _out(to_rows(estimates, w, body.p_max, datetime.now()), DynamicsRow) if estimates else []


@router.post("/save", response_model=list[DynamicsOut])
def save_dynamics(body: SaveIn, repo: VolFitterRepository = Depends(get_repo)) -> list[DynamicsOut]:
    """Store these rows (from a trial run) as their groups' current marks; other groups keep theirs."""
    groups = [r.group_name for r in body.rows]
    if len(set(groups)) != len(groups):
        raise HTTPException(422, "one row per group")
    rows = pd.DataFrame([r.model_dump() for r in body.rows])
    rows["created_ts"] = datetime.now().replace(microsecond=0)
    repo.insert_dynamics(rows[[c for c in rows.columns if c in _COLUMNS]])
    return _out(repo.fetch_current_dynamics(), DynamicsOut)


_COLUMNS = {"group_name", "created_ts", *DynamicsCoefs.NAMES, *(f"{k}_se" for k in DynamicsCoefs.NAMES),
            "n_changes", "n_names", "n_clusters", "window_start", "window_end", "smile_w", "p_max"}
