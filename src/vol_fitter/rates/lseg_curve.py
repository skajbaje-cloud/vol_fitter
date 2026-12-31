"""Read a zero curve from LSEG: the live one now, or its daily history.

A snap is used only if it is complete and current; anything else is kept with its reason and never used.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.rates.models import CurveDef, CurvePoint, CurveSnap
from vol_fitter.rates.settle import from_market, to_market
from vol_fitter.snapshot.lseg_client import LsegClient

logger = get_logger(__name__)

_LEAD_IN = timedelta(days=7)     # LSEG returns the first day of a history request only in part, so ask from earlier


def _leap_days(a: date, b: date) -> int:
    """How many 29 Februaries fall in (a, b]."""
    leaps = (date(y, 2, 29) for y in range(a.year, b.year + 1) if calendar.isleap(y))
    return sum(a < d <= b for d in leaps)


def zero_rate(quote: float, compounding: str, curve_date: date, maturity: date) -> float:
    """LSEG's yield in % -> continuously compounded decimal on ACT/365, giving LSEG's own discount factor.

    LSEG discounts annual yields as (1 + y)^(-n/365) with n the actual days less any 29 February.
    """
    if compounding == "annual":
        days = (maturity - curve_date).days
        n = days - _leap_days(curve_date, maturity)
        return float(np.log1p(quote / 100.0) * n / days) if days > 0 else float(np.log1p(quote / 100.0))
    if compounding == "continuous":
        return quote / 100.0
    raise ValueError(f"unknown compounding '{compounding}'")


def _as_date(v) -> date | None:
    """LSEG gives dates as timestamps, 'YYYY-MM-DD' text or 20271230 integers."""
    if v is None or pd.isna(v):
        return None
    d = pd.to_datetime(str(int(v)), format="%Y%m%d", errors="coerce") if isinstance(v, (int, float, np.number)) \
        else pd.to_datetime(v, errors="coerce")
    return None if pd.isna(d) else d.date()


def build_points(curve: CurveDef, curve_date: date, rows: dict[str, tuple]) -> tuple[tuple[CurvePoint, ...], str | None]:
    """rows: tenor -> (yield %, maturity). Returns the points and what is wrong with them (None if nothing)."""
    points, missing = [], []
    for tenor in curve.tenors:
        quote, maturity = rows.get(tenor, (None, None))
        quote, maturity = pd.to_numeric(quote, errors="coerce"), _as_date(maturity)
        if pd.isna(quote) or maturity is None:
            missing.append(tenor)
            continue
        points.append(CurvePoint(tenor, maturity, (maturity - curve_date).days / 365.0, float(quote),
                                 zero_rate(float(quote), curve.compounding, curve_date, maturity)))
    if missing:
        few = len(missing) <= 4
        return tuple(points), "no value for " + (", ".join(missing) if few else f"{len(missing)} of {len(curve.tenors)} tenors")
    x = [curve_date] + [p.maturity for p in points]
    if any(b <= a for a, b in zip(x, x[1:])):
        return tuple(points), "maturities aren't in increasing order after the curve date"
    return tuple(points), None


class CurveSnapper:
    """The live curve, right now."""

    def __init__(self, client: LsegClient):
        self.client = client

    def snap(self, curve: CurveDef, now: datetime | None = None) -> CurveSnap:
        now = (now or datetime.now()).replace(microsecond=0)
        today = to_market(now, curve.timezone).date()
        df = self.client.get_with_retry([curve.ric(t) for t in curve.tenors], [curve.quote_field, "MATUR_DATE", "VALUE_DT1"])
        got = {r["Instrument"]: r for r in df.to_dict("records")}
        rows, dates = {}, []
        for tenor in curve.tenors:
            r = got.get(curve.ric(tenor), {})
            rows[tenor] = (r.get(curve.quote_field), r.get("MATUR_DATE"))
            dates.append(_as_date(r.get("VALUE_DT1")))
        known = [d for d in dates if d is not None]
        value_date = min(known) if known else None     # the oldest point decides
        points, problem = build_points(curve, value_date or today, rows)
        status, reason = "ok", None
        if problem or value_date is None:
            status, reason = "failed", problem or "LSEG gave no value date"
        elif value_date < today:
            status, reason = "stale", f"LSEG's values are from {value_date}, not {today}"
        if status != "ok":
            logger.warning("%s: snap not usable (%s): %s", curve.name, status, reason)
        return CurveSnap(now, value_date, "live", status, points, reason, curve_id=curve.curve_id)


class CurveBackfill:
    """LSEG's daily closes, stamped at the end of their day so an intraday option snap never sees its own day's close."""

    def __init__(self, client: LsegClient):
        self.client = client

    def run(self, curve: CurveDef, start: date, end: date, now: datetime | None = None) -> tuple[list[CurveSnap], list[str]]:
        """Complete days as snaps (oldest first), and a line for each day left out."""
        now = now or datetime.now()
        rics = {t: curve.ric(t) for t in curve.tenors}
        h = self.client.history(list(rics.values()), [curve.history_field, "MATUR_DATE"], start - _LEAD_IN,
                                end + timedelta(days=1))
        snaps, left_out = [], []
        if h is None or h.empty:
            return snaps, [f"LSEG has no history from {start} to {end}"]
        for stamp, row in h.sort_index().iterrows():
            day = pd.Timestamp(stamp).date()
            snap_ts = from_market(datetime.combine(day, time.fromisoformat(config.DAILY_CURVE_TIME)), curve.timezone)
            if not start <= day <= end or snap_ts > now:       # today's close isn't in yet
                continue
            rows = {t: (row.get((ric, curve.history_field)), row.get((ric, "MATUR_DATE"))) for t, ric in rics.items()}
            points, problem = build_points(curve, day, rows)
            if problem:
                left_out.append(f"{day}: {problem}")
                continue
            snaps.append(CurveSnap(snap_ts, day, "daily", "ok", points, origin="backfill", curve_id=curve.curve_id))
        return snaps, left_out
