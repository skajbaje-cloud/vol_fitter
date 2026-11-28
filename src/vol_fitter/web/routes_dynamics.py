"""Smile-dynamics coefficients: read-only. They are estimated by scripts/estimate_dynamics.py."""
from __future__ import annotations

import math
from datetime import datetime

import pandas as pd
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.web.deps import get_repo

router = APIRouter(prefix="/api/dynamics", tags=["dynamics"])


class DynamicsOut(BaseModel):
    """One group's current mark. A pruned coefficient is 0 with se None."""
    group_name: str                  # "ALL" = pooled fallback for groups without their own row
    created_ts: datetime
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
    window_start: datetime | None
    window_end: datetime | None
    smile_w: float | None
    p_max: float | None


def _clean(v):
    """pandas NaN / NaT / numpy scalars -> JSON-able values (NaT has to_pydatetime too, so test for it first)."""
    if v is None or v is pd.NaT or (isinstance(v, float) and math.isnan(v)):
        return None
    if hasattr(v, "to_pydatetime"):
        return v.to_pydatetime()
    return v.item() if hasattr(v, "item") else v


@router.get("", response_model=list[DynamicsOut])
def current_dynamics(repo: VolFitterRepository = Depends(get_repo)) -> list[DynamicsOut]:
    df = repo.fetch_current_dynamics()
    return [DynamicsOut(**{k: _clean(r.get(k)) for k in DynamicsOut.model_fields}) for r in df.to_dict("records")]
