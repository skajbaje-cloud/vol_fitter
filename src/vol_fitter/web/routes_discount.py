"""The discounting spread: what box spreads imply over the curve, and the marks the user has saved."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, time

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query

from vol_fitter import config
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.rates.box import BoxSpread, suggestion
from vol_fitter.rates.market import NoCurveError, snap_rates
from vol_fitter.rates.models import SpreadMark
from vol_fitter.rates.settle import NEW_YORK, from_market, to_market
from vol_fitter.web.deps import get_repo
from vol_fitter.web.schemas_rates import BoxOut, SpreadMarkIn, SpreadMarkOut

router = APIRouter(prefix="/api/rates", tags=["rates"])


def _zone(repo: VolFitterRepository, currency: str) -> str:
    return next((c.timezone for c in repo.list_rate_curves() if c.currency == currency and c.is_default), NEW_YORK)


@router.get("/box/names", response_model=list[str])
def box_names(repo: VolFitterRepository = Depends(get_repo)) -> list[str]:
    """Names whose options are European, so call minus put gives the discount factor directly."""
    return [n.name for n in repo.list_names() if n.active and n.currency and n.name.startswith(".")]


@router.get("/box", response_model=BoxOut)
def box(name: str, snapshot_ts: datetime | None = Query(None, description="default: the latest snap"),
        repo: VolFitterRepository = Depends(get_repo)) -> BoxOut:
    rec = next((n for n in repo.list_names() if n.name == name), None)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Unknown underlying: {name}.")
    if not rec.currency:
        raise HTTPException(status_code=422, detail=f"Set a currency for {name} first (Underlyings tab).")
    snapshot_ts = snapshot_ts or repo.last_snapshot_times().get(rec.name_id)
    snap = repo.fetch_snapshot(rec.name_id, snapshot_ts) if snapshot_ts else None
    if not snap or not snap["spot"]:
        raise HTTPException(status_code=404, detail=f"No such snap of {name}.")
    try:
        rates = snap_rates(repo, rec.currency, snapshot_ts)
    except NoCurveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    points = BoxSpread().by_expiry(repo.fetch_quotes(rec.name_id, snapshot_ts), float(snap["spot"]), rates.view)
    return BoxOut(name=name, currency=rec.currency, snapshot_ts=snapshot_ts,
                  market_ts=to_market(snapshot_ts, rates.curve.timezone), curve_snap_id=rates.snap.snap_id,
                  curve_market_ts=to_market(rates.snap.snap_ts, rates.curve.timezone), curve_source=rates.snap.source,
                  suggested=suggestion(points), points=[asdict(p) for p in points])


@router.get("/discount-spread/{currency}", response_model=list[SpreadMarkOut])
def spread_marks(currency: str, clearing_house: str = config.DEFAULT_CLEARING_HOUSE,
                 repo: VolFitterRepository = Depends(get_repo)) -> list[SpreadMarkOut]:
    zone, marks = _zone(repo, currency), repo.list_spread_marks(currency, clearing_house)
    now = repo.spread_in_force(currency, clearing_house, datetime.now())
    return [SpreadMarkOut(mark_id=m.mark_id, currency=m.currency, clearing_house=m.clearing_house,
                          applies_from=to_market(m.applies_from, zone), entered_ts=to_market(m.entered_ts, zone), note=m.note,
                          points=[{"tenor_years": t, "spread": d} for t, d in m.points],
                          in_force=now is not None and m.mark_id == now.mark_id) for m in marks]


@router.post("/discount-spread/{currency}", response_model=list[SpreadMarkOut], status_code=201)
def save_spread(currency: str, body: SpreadMarkIn, repo: VolFitterRepository = Depends(get_repo)) -> list[SpreadMarkOut]:
    """A new mark; earlier ones stay as they were. It applies from the start of the given day in the curve's time zone."""
    if not any(c.currency == currency for c in repo.list_rate_curves()):
        raise HTTPException(status_code=404, detail=f"No {currency} rate curve is set up.")
    start = from_market(datetime.combine(body.applies_from, time()), _zone(repo, currency))
    points = tuple(sorted((float(p.tenor_years), float(p.spread)) for p in body.points))
    if len(np.unique([t for t, _ in points])) != len(points):
        raise HTTPException(status_code=422, detail="The same maturity appears twice.")
    repo.save_spread_mark(SpreadMark(currency, body.clearing_house, start, points, note=body.note or None))
    return spread_marks(currency, body.clearing_house, repo)
