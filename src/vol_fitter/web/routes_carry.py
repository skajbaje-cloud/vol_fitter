"""The Dividends tab: calls passed on to the carry service, so the browser still talks to one port."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from vol_fitter import config
from vol_fitter.carry.service import CarryService, CarryServiceError
from vol_fitter.web.deps import get_job_queue
from vol_fitter.web.jobs import JobQueue

router = APIRouter(prefix="/api/carry", tags=["carry"])


@lru_cache(maxsize=1)
def get_carry() -> CarryService:
    return CarryService()


def _json(call) -> Response:
    try:
        return Response(call(), media_type="application/json")
    except CarryServiceError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc


async def body_of(request: Request) -> bytes:
    return await request.body()


@router.get("/{name}/schedule")
def schedule(name: str, snapshot_ts: datetime | None = None, carry: CarryService = Depends(get_carry)) -> Response:
    """Curve 1: LSEG's dividends from today, or from the day of the snap they will be checked against."""
    return _json(lambda: carry.get("schedule", name, **({"snapshot_ts": snapshot_ts.isoformat()} if snapshot_ts else {})))


@router.get("/{name}/snap")
def snap(name: str, snapshot_ts: datetime, carry: CarryService = Depends(get_carry)) -> Response:
    """The rates and expiries a snap gives to check dividends against."""
    return _json(lambda: carry.get("snap", name, snapshot_ts=snapshot_ts.isoformat()))


@router.get("/{name}/rlhf")
def rlhf(name: str, carry: CarryService = Depends(get_carry)) -> Response:
    """Curve 3, or why there isn't one yet."""
    return _json(lambda: carry.get("rlhf", name))


@router.post("/first-guess")
def first_guess(body: bytes = Depends(body_of), carry: CarryService = Depends(get_carry)) -> Response:
    """Curve 2."""
    return _json(lambda: carry.post("first-guess", body, config.CARRY_FIT_TIMEOUT_S))


@router.post("/vols")
def vols(body: bytes = Depends(body_of), carry: CarryService = Depends(get_carry)) -> Response:
    return _json(lambda: carry.post("vols", body))


@router.post("/level")
def level(body: bytes = Depends(body_of), carry: CarryService = Depends(get_carry)) -> Response:
    """The starting stock level for dividends and repo already set, on this snap."""
    return _json(lambda: carry.post("level", body))


@router.post("/dividends/fetch")
def fetch_dividends(body: bytes = Depends(body_of), carry: CarryService = Depends(get_carry),
                    queue: JobQueue = Depends(get_job_queue)) -> Response:
    """Ask LSEG again. Not while this console is reading LSEG itself."""
    if any(j.status in ("queued", "running") for j in queue.list_jobs()):
        raise HTTPException(status_code=409, detail="A snapshot is reading from LSEG. Try again when it has finished.")
    return _json(lambda: carry.post("dividends/fetch", body, config.CARRY_LSEG_TIMEOUT_S))
