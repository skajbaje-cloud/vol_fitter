"""Div repo inputs: discount curves by currency, repo curves and dividends by name, and the forwards they give.

Every save is a new version (as_of: the first snapshot date it applies to); nothing is overwritten. A forward is
never stored: /forward builds it from a snapshot's own spot, next to the snapshot's implied one.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.div_repo import DivRepoError
from vol_fitter.div_repo.source import div_repo_maturities, load_div_repo
from vol_fitter.web.deps import get_repo, require_name
from vol_fitter.web.schemas_names import CURRENCY_PATTERN

router = APIRouter(prefix="/api/div-repo", tags=["div repo"])

Kind = Literal["discount", "repo", "divs"]


class RatePoint(BaseModel):
    tenor_years: float = Field(ge=0, le=100)
    rate: float = Field(ge=-0.5, le=0.5)              # continuously compounded, decimal


class DivPoint(BaseModel):
    ex_date: date
    amount: float = Field(ge=0)
    kind: Literal["announced", "projected"] = "announced"


class VersionIn(BaseModel):
    as_of: date
    note: str | None = Field(default=None, max_length=255)
    rates: list[RatePoint] = Field(default_factory=list, max_length=200)
    divs: list[DivPoint] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _unique_tenors(self):
        tenors = [p.tenor_years for p in self.rates]
        if len(set(tenors)) != len(tenors):
            raise ValueError("each tenor once")
        return self


class VersionOut(BaseModel):
    version_id: int
    as_of: date
    entered_ts: datetime
    note: str | None
    rates: list[RatePoint] = []
    divs: list[DivPoint] = []


class ForwardRow(BaseModel):
    expiry: date
    T: float | None                       # business years, the vols' time
    tau: float                            # calendar years, ACT/365, the rates' time
    implied_forward: float | None
    implied_discount_factor: float | None
    div_repo_forward: float | None
    div_repo_discount_factor: float | None
    diff_bp: float | None                 # div repo forward / implied - 1, in bp


class ForwardOut(BaseModel):
    name: str
    currency: str | None
    forward_source: str
    snapshot_ts: datetime | None
    spot: float | None
    versions: dict[str, int | None]       # discount / repo / divs version in force on the snapshot's date
    error: str | None                     # why there's no div repo forward (missing currency or discount curve)
    rows: list[ForwardRow]


def _key(kind: str, key: str, repo: VolFitterRepository):
    if kind == "discount":
        if not re.fullmatch(CURRENCY_PATTERN, key):
            raise HTTPException(status_code=400, detail=f"'{key}' isn't a currency code (three capitals, e.g. USD).")
        return key
    return require_name(repo, key).name_id


def _version(repo: VolFitterRepository, kind: str, v: dict) -> VersionOut:
    rows = repo.div_repo_rows(kind, v["version_id"])
    return VersionOut(version_id=v["version_id"], as_of=v["as_of"], entered_ts=v["entered_ts"], note=v["note"],
                      **({"divs": rows} if kind == "divs" else {"rates": rows}))


@router.get("/currencies", response_model=list[str])
def currencies(repo: VolFitterRepository = Depends(get_repo)) -> list[str]:
    names = {r.currency for r in repo.list_names() if r.currency}
    return sorted(names | set(repo.div_repo_currencies()))


@router.get("/{kind}/{key}", response_model=list[VersionOut])
def versions(kind: Kind, key: str, repo: VolFitterRepository = Depends(get_repo)) -> list[VersionOut]:
    """Every version, newest first, each with its points."""
    return [_version(repo, kind, v) for v in repo.list_div_repo_versions(kind, _key(kind, key, repo))]


@router.post("/{kind}/{key}", response_model=VersionOut, status_code=201)
def save(kind: Kind, key: str, body: VersionIn, repo: VolFitterRepository = Depends(get_repo)) -> VersionOut:
    k = _key(kind, key, repo)
    if kind == "divs":
        if body.rates:
            raise HTTPException(status_code=400, detail="dividends take divs, not rates")
        rows = [d.model_dump() for d in body.divs]
    else:
        if body.divs:
            raise HTTPException(status_code=400, detail=f"a {kind} curve takes rates, not divs")
        if kind == "discount" and not body.rates:
            raise HTTPException(status_code=400, detail="a discount curve needs at least one point")
        rows = [r.model_dump() for r in body.rates]
    vid = repo.save_div_repo_version(kind, k, body.as_of, rows, body.note)
    return _version(repo, kind, next(v for v in repo.list_div_repo_versions(kind, k) if v["version_id"] == vid))


@router.get("/forward", response_model=ForwardOut)
def forward(name: str, snapshot_ts: datetime | None = Query(None),
            repo: VolFitterRepository = Depends(get_repo)) -> ForwardOut:
    """A snapshot's implied forwards next to the div repo's (its latest snapshot if none is given)."""
    rec = require_name(repo, name)
    stamps = repo.list_snapshot_timestamps(rec.name_id)
    ts = snapshot_ts or (pd.Timestamp(stamps[0]).to_pydatetime() if stamps else None)
    base = dict(name=rec.name, currency=rec.currency, forward_source=rec.forward_source or "implied", snapshot_ts=ts)
    if ts is None:
        return ForwardOut(**base, spot=None, versions={}, error="no snapshot yet", rows=[])
    spot = (repo.fetch_snapshot(rec.name_id, ts) or {}).get("spot")
    mats = repo.fetch_maturity_params(rec.name_id, ts).sort_values("expiry_date")
    on = pd.Timestamp(ts).date()
    try:
        dr = load_div_repo(repo, rec, on)
        built = div_repo_maturities(dr, float(spot), mats) if spot is not None else None
        versions, error = {"discount": dr.discount.version_id, "repo": dr.repo.version_id,
                           "divs": dr.divs_version_id}, None
    except DivRepoError as e:
        dr, built, versions, error = None, None, {}, str(e)
    rows = []
    for i, r in enumerate(mats.itertuples()):
        f_imp = _num(r.forward)
        f_dr = _num(built["forward"].iloc[i]) if built is not None else None
        rows.append(ForwardRow(
            expiry=r.expiry_date, T=_num(r.T), tau=float((pd.Timestamp(r.expiry_date).date() - on).days / 365.0),
            implied_forward=f_imp, implied_discount_factor=_num(r.discount_factor), div_repo_forward=f_dr,
            div_repo_discount_factor=_num(built["discount_factor"].iloc[i]) if built is not None else None,
            diff_bp=1e4 * (f_dr / f_imp - 1) if f_dr and f_imp else None))
    return ForwardOut(**base, spot=spot, versions=versions, error=error, rows=rows)


def _num(v) -> float | None:
    return float(v) if v is not None and np.isfinite(v) else None
