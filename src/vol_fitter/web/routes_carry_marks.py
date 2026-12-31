"""Contribute dividends and repo from the Dividends tab, and read them back. Fits on American pricing and Excel use them."""
from __future__ import annotations

import json
from datetime import date, datetime, time

from fastapi import APIRouter, Depends

from vol_fitter import config
from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.carry.service import CarryService, CarryServiceError
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.logging_setup import get_logger
from vol_fitter.web.deps import get_repo, require_name
from vol_fitter.web.routes_carry import get_carry
from vol_fitter.web.schemas_carry import CarryMarkIn, CarryMarkOut, CarryMarkSaved, MarkedDivIO

logger = get_logger(__name__)
NOTHING_TO_LEARN = (409, 422)          # the snap has no curve or spread, or too few quotes for a forward
router = APIRouter(prefix="/api/carry", tags=["carry"])


def _out(m: CarryMark) -> CarryMarkOut:
    return CarryMarkOut(**{k: getattr(m, k) for k in ("mark_id", "snapshot_ts", "repo", "started_from", "note", "entered_ts")},
                        dividends=[MarkedDivIO(**vars(d)) for d in m.divs])


@router.get("/{name}/marks", response_model=list[CarryMarkOut])
def marks(name: str, repo: VolFitterRepository = Depends(get_repo)) -> list[CarryMarkOut]:
    """The latest first."""
    return [_out(m) for m in repo.list_carry_marks(require_name(repo, name).name_id)]


@router.post("/{name}/marks", response_model=CarryMarkSaved, status_code=201)
def contribute(name: str, body: CarryMarkIn, repo: VolFitterRepository = Depends(get_repo),
               carry: CarryService = Depends(get_carry)) -> CarryMarkSaved:
    """A new mark; earlier ones stay as they were. It needs no snap, curve or spread, and applies from the name's newest
    snap on. With a snap, the carry service keeps a copy, with curves 1 and 2, to learn from."""
    rec = require_name(repo, name)
    snap = repo.last_snapshot_times().get(rec.name_id)
    mark = CarryMark(rec.name_id, snap or datetime.combine(date.today(), time.min), body.repo, body.started_from,
                     tuple(MarkedDiv(**d.model_dump()) for d in body.dividends), body.note.strip() or None)
    mark_id = repo.save_carry_mark(mark)
    logger.info("%s: contributed carry mark %d (%d dividends, repo %.1fbp), from %s on", name, mark_id, len(mark.divs), 1e4 * mark.repo, mark.snapshot_ts)
    return CarryMarkSaved(mark_id=mark_id, warning=_keep_for_training(carry, name, mark_id, mark) if snap else None, marks=marks(name, repo))


def _keep_for_training(carry: CarryService, name: str, mark_id: int, mark: CarryMark) -> str | None:
    copy = {"name": name, "snapshot_ts": mark.snapshot_ts.isoformat(), "mark_id": mark_id, "repo": mark.repo,
            "dividends": [{"ex_date": d.ex_date.isoformat(), "amount": d.amount, "kind": d.kind, "fixed": d.kind == "announced" and not d.edited}
                          for d in mark.divs if d.amount > 0]}
    try:
        carry.post("contributions", json.dumps(copy), config.CARRY_FIT_TIMEOUT_S)      # works the first guess out again if it has to
    except CarryServiceError as exc:
        if exc.status in NOTHING_TO_LEARN:
            logger.info("%s: carry mark %d has no training copy: %s", name, mark_id, exc.detail)
            return None
        logger.warning("%s: carry mark %d has no training copy: %s", name, mark_id, exc.detail)
        return f"Saved, but the copy for training wasn't: {exc.detail}"
    return None
