"""Rate curves: which LSEG curve each currency uses, snap it now, fill in past days, look at what's stored."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError

from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.pricing.business_time import calendar_code, market_today, trading_sessions
from vol_fitter.rates.models import CurveDef, CurveSnap
from vol_fitter.rates.settle import to_market
from vol_fitter.web.deps import get_job_queue, get_repo
from vol_fitter.web.job_out import job_out
from vol_fitter.web.jobs import JobQueue
from vol_fitter.web.schemas import JobOut
from vol_fitter.web.schemas_rates import BackfillIn, CurveIn, CurveOut, CurveSnapDetailOut, CurveSnapOut

router = APIRouter(prefix="/api/rates", tags=["rates"])
_MAX_BACKFILL_DAYS = 800


def _require_curve(repo: VolFitterRepository, curve_id: int) -> CurveDef:
    curve = repo.get_rate_curve(curve_id)
    if curve is None:
        raise HTTPException(status_code=404, detail=f"No rate curve {curve_id}.")
    return curve


def _snap_fields(snap: CurveSnap, timezone: str) -> dict:
    d = asdict(snap)
    return {**d, "market_ts": to_market(snap.snap_ts, timezone), "n_points": len(snap.points)}


def _curve_out(repo: VolFitterRepository, curve: CurveDef) -> CurveOut:
    snap = repo.curve_in_force(curve.curve_id, datetime.now())
    old = None
    if snap and snap.value_date:
        days = trading_sessions(calendar_code(curve.timezone))
        today = np.datetime64(market_today(curve.timezone), "D")
        old = int(((days > np.datetime64(snap.value_date, "D")) & (days <= today)).sum())
    return CurveOut(**asdict(curve), name=curve.name, sessions_old=old,
                    in_force=CurveSnapOut(**_snap_fields(snap, curve.timezone)) if snap else None)


def _save(repo: VolFitterRepository, curve: CurveDef) -> CurveOut:
    try:
        curve_id = repo.save_rate_curve(curve)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail=f"There is already a curve called {curve.name}.") from exc
    return _curve_out(repo, repo.get_rate_curve(curve_id))


@router.get("/curves", response_model=list[CurveOut])
def curves(repo: VolFitterRepository = Depends(get_repo)) -> list[CurveOut]:
    return [_curve_out(repo, c) for c in repo.list_rate_curves()]


@router.post("/curves", response_model=CurveOut, status_code=201)
def add_curve(body: CurveIn, repo: VolFitterRepository = Depends(get_repo)) -> CurveOut:
    return _save(repo, CurveDef(**{**body.model_dump(), "tenors": tuple(body.tenors)}))


@router.put("/curves/{curve_id}", response_model=CurveOut)
def change_curve(curve_id: int, body: CurveIn, repo: VolFitterRepository = Depends(get_repo)) -> CurveOut:
    """New settings apply from the next snap; stored snaps keep the values they were taken with."""
    old = _require_curve(repo, curve_id)
    if body.currency != old.currency:
        raise HTTPException(status_code=400, detail="A curve's currency can't change; add another curve instead.")
    if old.is_default and not body.is_default:
        raise HTTPException(status_code=400, detail=f"{old.currency} needs a default curve; make another one the default instead.")
    return _save(repo, CurveDef(**{**body.model_dump(), "tenors": tuple(body.tenors)}, curve_id=curve_id))


def _submit(jobs: JobQueue, curve: CurveDef, payload: dict) -> JobOut:
    if jobs.has_live("rates", curve.name):
        raise HTTPException(status_code=409, detail=f"{curve.name} is already being read from LSEG.")
    return job_out(jobs.submit("rates", curve.name, {"curve_id": curve.curve_id, **payload}))


@router.post("/curves/{curve_id}/snap", response_model=JobOut, status_code=202)
def snap_now(curve_id: int, repo: VolFitterRepository = Depends(get_repo), jobs: JobQueue = Depends(get_job_queue)) -> JobOut:
    return _submit(jobs, _require_curve(repo, curve_id), {"mode": "snap"})


@router.post("/curves/{curve_id}/backfill", response_model=JobOut, status_code=202)
def backfill(curve_id: int, body: BackfillIn, repo: VolFitterRepository = Depends(get_repo),
             jobs: JobQueue = Depends(get_job_queue)) -> JobOut:
    if body.end < body.start:
        raise HTTPException(status_code=400, detail="The last day is before the first.")
    if body.end - body.start > timedelta(days=_MAX_BACKFILL_DAYS):
        raise HTTPException(status_code=400, detail=f"At most {_MAX_BACKFILL_DAYS} days at a time.")
    return _submit(jobs, _require_curve(repo, curve_id), {"mode": "backfill", "start": body.start, "end": body.end})


@router.get("/curves/{curve_id}/snaps", response_model=list[CurveSnapOut])
def snaps(curve_id: int, limit: int = Query(200, ge=1, le=2000),
          repo: VolFitterRepository = Depends(get_repo)) -> list[CurveSnapOut]:
    """Newest first, unusable ones included."""
    curve = _require_curve(repo, curve_id)
    return [CurveSnapOut(**s, market_ts=to_market(s["snap_ts"], curve.timezone)) for s in repo.list_rate_snaps(curve_id, limit)]


@router.get("/snaps/{snap_id}", response_model=CurveSnapDetailOut)
def snap_detail(snap_id: int, repo: VolFitterRepository = Depends(get_repo)) -> CurveSnapDetailOut:
    snap = repo.get_rate_snap(snap_id)
    if snap is None:
        raise HTTPException(status_code=404, detail=f"No curve snap {snap_id}.")
    return CurveSnapDetailOut(**_snap_fields(snap, _require_curve(repo, snap.curve_id).timezone))
