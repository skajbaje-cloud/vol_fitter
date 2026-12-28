"""Snap a rate curve, or fill in its past days, and store it -- run by the web job queue."""
from __future__ import annotations

import time
from datetime import date

from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.models import RateRunResult
from vol_fitter.rates.lseg_curve import CurveBackfill, CurveSnapper
from vol_fitter.rates.models import CurveDef
from vol_fitter.snapshot.lseg_client import LsegClient

logger = get_logger(__name__)


def _require_curve(repo: VolFitterRepository, curve_id: int) -> CurveDef:
    curve = repo.get_rate_curve(curve_id)
    if curve is None:
        raise ValueError(f"no rate curve {curve_id}")
    return curve


def run_rate_snap(repo: VolFitterRepository, curve_id: int, origin: str = "manual") -> RateRunResult:
    """Store the live curve. A stale or incomplete one is stored too, with its reason, but never used."""
    t0 = time.time()
    curve = _require_curve(repo, curve_id)
    with LsegClient() as client:
        snap = CurveSnapper(client).snap(curve)
    snap_id = repo.save_rate_snap(curve_id, snap, origin=origin)
    logger.info("%s: stored snap %d (%s, %d points)", curve.name, snap_id, snap.status, len(snap.points))
    return RateRunResult(curve_id=curve_id, name=curve.name, mode="snap", status=snap.status, reason=snap.reason,
                         snap_id=snap_id, snap_ts=snap.snap_ts, n_stored=1, duration_sec=time.time() - t0)


def run_rate_backfill(repo: VolFitterRepository, curve_id: int, start: date, end: date) -> RateRunResult:
    """Store every complete daily curve in [start, end] that isn't stored yet."""
    t0 = time.time()
    curve = _require_curve(repo, curve_id)
    with LsegClient() as client:
        snaps, left_out = CurveBackfill(client).run(curve, start, end)
    have = repo.rate_snap_times(curve_id, "daily")
    new = [s for s in snaps if s.snap_ts not in have]
    for snap in new:
        repo.save_rate_snap(curve_id, snap)
    for line in left_out:
        logger.warning("%s: day left out, %s", curve.name, line)
    logger.info("%s: stored %d daily curves, %d were there already, %d left out", curve.name, len(new),
                len(snaps) - len(new), len(left_out))
    return RateRunResult(curve_id=curve_id, name=curve.name, mode="backfill", status="ok" if snaps else "failed",
                         reason="; ".join(left_out) or None, n_stored=len(new), n_already=len(snaps) - len(new),
                         duration_sec=time.time() - t0)


def run_rate_job(repo: VolFitterRepository, payload: dict) -> RateRunResult:
    if payload["mode"] == "backfill":
        return run_rate_backfill(repo, payload["curve_id"], payload["start"], payload["end"])
    return run_rate_snap(repo, payload["curve_id"], payload.get("origin", "manual"))
