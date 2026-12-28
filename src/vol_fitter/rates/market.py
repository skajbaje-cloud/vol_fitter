"""The curve and discounting spread an option snap is priced on: the ones in force when it was taken."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from vol_fitter import config
from vol_fitter.rates.curve_view import CurveView
from vol_fitter.rates.models import CurveDef, CurveSnap, SpreadMark
from vol_fitter.rates.settle import SettleClock


class NoCurveError(LookupError):
    """No usable rate curve for a snap; the message says what to do about it."""


@dataclass(frozen=True)
class SnapRates:
    curve: CurveDef
    snap: CurveSnap
    mark: SpreadMark | None          # None: the user hasn't marked a discounting spread for that time
    view: CurveView


def snap_rates(repo, currency: str, snapshot_ts: datetime, clearing_house: str = config.DEFAULT_CLEARING_HOUSE) -> SnapRates:
    curve = next((c for c in repo.list_rate_curves() if c.currency == currency and c.is_default), None)
    if curve is None:
        raise NoCurveError(f"No {currency} rate curve is set up. Add it on the Rates tab.")
    snap = repo.curve_in_force(curve.curve_id, snapshot_ts)
    if snap is None:
        raise NoCurveError(f"No {curve.name} curve is stored for that time. Fill in past days on the Rates tab.")
    mark = repo.spread_in_force(currency, clearing_house, snapshot_ts)
    clock = SettleClock(curve.timezone)
    return SnapRates(curve, snap, mark, CurveView(snap.points, clock.market_date(snapshot_ts), clock, mark.points if mark else ()))
