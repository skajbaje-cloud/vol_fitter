"""Rate curve settings and snaps, mixed into VolFitterRepository. A stored snap is never changed."""
from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import func, insert, select, update

from vol_fitter import config
from vol_fitter.db.schema_rates import rate_curve_points, rate_curve_slots, rate_curve_snaps, rate_curves
from vol_fitter.rates.models import CurveDef, CurvePoint, CurveSnap

_POINT_COLS = ("tenor", "maturity", "tenor_years", "quote", "zero_rate")
_SNAP_COLS = ("snap_id", "curve_id", "snap_ts", "value_date", "source", "origin", "status", "reason")


def _curve(row) -> CurveDef:
    d = dict(row._mapping)
    d.pop("created_ts")
    return CurveDef(**{**d, "tenors": tuple(d["tenors"].split(","))})


class RateQueriesMixin:
    """Needs self.engine from VolFitterRepository."""

    def list_rate_curves(self) -> list[CurveDef]:
        c = rate_curves.c
        with self.engine.connect() as conn:
            return [_curve(r) for r in conn.execute(select(rate_curves).order_by(c.currency, c.is_default.desc(), c.label))]

    def get_rate_curve(self, curve_id: int) -> CurveDef | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(rate_curves).where(rate_curves.c.curve_id == curve_id)).first()
        return _curve(row) if row else None

    def save_rate_curve(self, curve: CurveDef) -> int:
        """Add the curve (no curve_id), with the usual snap times, or change its settings. A currency keeps
        exactly one default. An existing curve's days and on/off belong to its schedule and are left alone."""
        c = rate_curves.c
        values = {k: getattr(curve, k) for k in ("currency", "label", "ric_pattern", "quote_field", "history_field",
                                                 "compounding", "timezone")}
        values["tenors"] = ",".join(curve.tenors)
        with self.engine.begin() as conn:
            others = conn.execute(select(c.curve_id).where(
                c.currency == curve.currency, c.is_default, c.curve_id != (curve.curve_id or 0))).first()
            values["is_default"] = curve.is_default or others is None
            if curve.curve_id is None:
                curve_id = conn.execute(insert(rate_curves).values(
                    **values, days=curve.days, enabled=curve.enabled,
                    created_ts=datetime.now().replace(microsecond=0))).inserted_primary_key[0]
                conn.execute(insert(rate_curve_slots), [{"curve_id": curve_id, "local_time": time.fromisoformat(t)}
                                                        for t in config.RATE_SNAP_TIMES])
            else:
                curve_id = curve.curve_id
                conn.execute(update(rate_curves).where(c.curve_id == curve_id).values(**values))
            if values["is_default"]:
                conn.execute(update(rate_curves).where(c.currency == curve.currency, c.curve_id != curve_id)
                             .values(is_default=False))
        return int(curve_id)

    def save_rate_snap(self, curve_id: int, snap: CurveSnap, origin: str | None = None) -> int:
        with self.engine.begin() as conn:
            snap_id = conn.execute(insert(rate_curve_snaps).values(
                curve_id=curve_id, snap_ts=snap.snap_ts, value_date=snap.value_date, source=snap.source,
                origin=origin or snap.origin, status=snap.status, reason=(snap.reason or "")[:255] or None)).inserted_primary_key[0]
            if snap.points:
                conn.execute(insert(rate_curve_points),
                             [{"snap_id": snap_id, **{k: getattr(p, k) for k in _POINT_COLS}} for p in snap.points])
        return int(snap_id)

    def rate_snap_times(self, curve_id: int, source: str) -> set[datetime]:
        s = rate_curve_snaps.c
        with self.engine.connect() as conn:
            return {r[0] for r in conn.execute(select(s.snap_ts).where(s.curve_id == curve_id, s.source == source))}

    def list_rate_snaps(self, curve_id: int, limit: int = 200) -> list[dict]:
        """Newest first, without the points (n_points says how many)."""
        s, p = rate_curve_snaps, rate_curve_points
        n = select(func.count()).where(p.c.snap_id == s.c.snap_id).scalar_subquery().label("n_points")
        q = (select(*[s.c[k] for k in _SNAP_COLS], n).where(s.c.curve_id == curve_id)
             .order_by(s.c.snap_ts.desc(), s.c.snap_id.desc()).limit(limit))
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(q)]

    def get_rate_snap(self, snap_id: int) -> CurveSnap | None:
        s, p = rate_curve_snaps, rate_curve_points
        with self.engine.connect() as conn:
            row = conn.execute(select(*[s.c[k] for k in _SNAP_COLS]).where(s.c.snap_id == snap_id)).first()
            if row is None:
                return None
            pts = conn.execute(select(*[p.c[k] for k in _POINT_COLS]).where(p.c.snap_id == snap_id).order_by(p.c.maturity))
            return CurveSnap(**row._mapping, points=tuple(CurvePoint(**r._mapping) for r in pts))

    def curve_in_force(self, curve_id: int, ts: datetime) -> CurveSnap | None:
        """The newest usable snap at or before ts: what an option snap taken at ts is priced on."""
        s = rate_curve_snaps.c
        q = (select(s.snap_id).where(s.curve_id == curve_id, s.status == "ok", s.snap_ts <= ts)
             .order_by(s.snap_ts.desc(), s.snap_id.desc()).limit(1))
        with self.engine.connect() as conn:
            row = conn.execute(q).first()
        return self.get_rate_snap(row[0]) if row else None
