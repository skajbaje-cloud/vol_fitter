"""When each rate curve is snapped: up to five times a day in the curve's own time zone."""
from __future__ import annotations

from datetime import time

from fastapi import APIRouter, Depends, HTTPException

from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.scheduling.clock import days_to_mask, mask_to_days, next_firing
from vol_fitter.scheduling.scheduler import utcnow
from vol_fitter.web.deps import get_repo
from vol_fitter.web.routes_schedule import run_out
from vol_fitter.web.schemas_rates import RateScheduleIn, RateScheduleRowOut

router = APIRouter(prefix="/api/rates", tags=["rates"])


@router.get("/schedule", response_model=list[RateScheduleRowOut])
def rate_schedule(repo: VolFitterRepository = Depends(get_repo)) -> list[RateScheduleRowOut]:
    now, last = utcnow(), {}
    for r in repo.recent_rate_runs(200):
        last.setdefault(r.name_id, r)
    rows = []
    for e in repo.list_rate_schedules():
        nxt = next_firing(e, now) if e.enabled else None
        rows.append(RateScheduleRowOut(
            curve_id=e.name_id, name=e.name, timezone=e.timezone, enabled=e.enabled, days=mask_to_days(e.days),
            times=[f"{t:%H:%M}" for t in e.times], next_fire_utc=nxt.fire_utc if nxt else None,
            next_fire_label=nxt.local_label if nxt else None, last_run=run_out(last.get(e.name_id))))
    return rows


@router.put("/schedule/{curve_id}", response_model=list[RateScheduleRowOut])
def save_rate_schedule(curve_id: int, body: RateScheduleIn, repo: VolFitterRepository = Depends(get_repo)) -> list[RateScheduleRowOut]:
    if repo.get_rate_curve(curve_id) is None:
        raise HTTPException(status_code=404, detail=f"No rate curve {curve_id}.")
    repo.replace_rate_schedule(curve_id, [time.fromisoformat(t) for t in body.times], days_to_mask(body.days), body.enabled)
    return rate_schedule(repo)
