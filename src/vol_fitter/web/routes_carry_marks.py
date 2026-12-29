"""Contribute dividends and repo from the Dividends tab, and read them back. Fits don't use them yet."""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException

from vol_fitter import config
from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.carry.service import CarryService, CarryServiceError
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.logging_setup import get_logger
from vol_fitter.rates.market import NoCurveError, snap_rates
from vol_fitter.rates.settle import NEW_YORK, to_market
from vol_fitter.web.deps import get_repo, require_name
from vol_fitter.web.routes_carry import get_carry
from vol_fitter.web.schemas_carry import CarryMarkIn, CarryMarkOut, CarryMarkSaved, MarkedDivIO

logger = get_logger(__name__)
router = APIRouter(prefix="/api/carry", tags=["carry"])


def _out(m: CarryMark, in_force: int | None) -> CarryMarkOut:
    return CarryMarkOut(**{k: getattr(m, k) for k in ("mark_id", "snapshot_ts", "curve_snap_id", "discount_mark_id", "level", "repo", "started_from", "note", "entered_ts")},
                        market_ts=to_market(m.snapshot_ts, NEW_YORK), dividends=[MarkedDivIO(**vars(d)) for d in m.divs], in_force=m.mark_id == in_force)


@router.get("/{name}/marks", response_model=list[CarryMarkOut])
def marks(name: str, snapshot_ts: datetime | None = None, repo: VolFitterRepository = Depends(get_repo)) -> list[CarryMarkOut]:
    """Newest snap first. in_force: the one a snap at snapshot_ts (default: now) uses."""
    name_id = require_name(repo, name).name_id
    now = repo.carry_mark_in_force(name_id, snapshot_ts or datetime.now())
    return [_out(m, now.mark_id if now else None) for m in repo.list_carry_marks(name_id)]


@router.post("/{name}/marks", response_model=CarryMarkSaved, status_code=201)
def contribute(name: str, body: CarryMarkIn, repo: VolFitterRepository = Depends(get_repo),
               carry: CarryService = Depends(get_carry)) -> CarryMarkSaved:
    """A new mark; earlier ones stay as they were. The carry service then keeps a copy, with curves 1 and 2, to learn from."""
    rec = require_name(repo, name)
    if repo.fetch_snapshot(rec.name_id, body.snapshot_ts) is None:
        raise HTTPException(status_code=404, detail=f"No such snap of {name}.")
    try:
        rates = snap_rates(repo, rec.currency or "", body.snapshot_ts)
    except NoCurveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if rates.snap.snap_id != body.curve_snap_id or rates.mark is None or rates.mark.mark_id != body.discount_mark_id:
        raise HTTPException(status_code=409, detail="The rate curve or discounting spread for this snap has changed since you opened it. Open the snap again, then contribute.")
    mark = CarryMark(rec.name_id, body.snapshot_ts, body.curve_snap_id, body.discount_mark_id, body.level, body.repo, body.started_from,
                     tuple(MarkedDiv(**d.model_dump()) for d in body.dividends), body.note.strip() or None)
    mark_id = repo.save_carry_mark(mark)
    logger.info("%s: contributed carry mark %d (%d dividends, repo %.1fbp) on %s", name, mark_id, len(mark.divs), 1e4 * mark.repo, mark.snapshot_ts)
    return CarryMarkSaved(mark_id=mark_id, warning=_keep_for_training(carry, name, mark_id, mark), marks=marks(name, body.snapshot_ts, repo))


def _keep_for_training(carry: CarryService, name: str, mark_id: int, mark: CarryMark) -> str | None:
    copy = {"name": name, "snapshot_ts": mark.snapshot_ts.isoformat(), "mark_id": mark_id, "repo": mark.repo,
            "dividends": [{"ex_date": d.ex_date.isoformat(), "amount": d.amount, "kind": d.kind, "fixed": d.kind == "announced" and not d.edited}
                          for d in mark.divs if d.amount > 0]}
    try:
        carry.post("contributions", json.dumps(copy), config.CARRY_FIT_TIMEOUT_S)      # works the first guess out again if it has to
    except CarryServiceError as exc:
        logger.warning("%s: carry mark %d has no training copy: %s", name, mark_id, exc.detail)
        return f"Saved, but the copy for training wasn't: {exc.detail}"
    return None
