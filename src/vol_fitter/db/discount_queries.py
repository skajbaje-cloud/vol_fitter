"""Discounting spreads the user has marked, by currency and clearing house. A stored mark is never changed."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import insert, select

from vol_fitter.db.schema_rates import discount_spread_marks, discount_spread_points
from vol_fitter.rates.models import SpreadMark

_COLS = ("mark_id", "currency", "clearing_house", "applies_from", "entered_ts", "note")


class DiscountQueriesMixin:
    """Needs self.engine from VolFitterRepository."""

    def save_spread_mark(self, mark: SpreadMark) -> int:
        with self.engine.begin() as conn:
            mark_id = conn.execute(insert(discount_spread_marks).values(
                currency=mark.currency, clearing_house=mark.clearing_house, applies_from=mark.applies_from,
                entered_ts=mark.entered_ts or datetime.now().replace(microsecond=0), note=mark.note)).inserted_primary_key[0]
            conn.execute(insert(discount_spread_points),
                         [{"mark_id": mark_id, "tenor_years": t, "spread": d} for t, d in mark.points])
        return int(mark_id)

    def list_spread_marks(self, currency: str, clearing_house: str, limit: int = 100) -> list[SpreadMark]:
        """The one in force latest comes first."""
        return self._spread_marks(currency, clearing_house, limit)

    def spread_in_force(self, currency: str, clearing_house: str, ts: datetime) -> SpreadMark | None:
        """The mark an option snap taken at ts is discounted with: the latest to apply, the last entered on a tie."""
        found = self._spread_marks(currency, clearing_house, 1, discount_spread_marks.c.applies_from <= ts)
        return found[0] if found else None

    def _spread_marks(self, currency: str, clearing_house: str, limit: int, *where) -> list[SpreadMark]:
        m, p = discount_spread_marks.c, discount_spread_points.c
        q = (select(*[m[k] for k in _COLS]).where(m.currency == currency, m.clearing_house == clearing_house, *where)
             .order_by(m.applies_from.desc(), m.mark_id.desc()).limit(limit))
        with self.engine.connect() as conn:
            rows = conn.execute(q).all()
            pts: dict[int, list[tuple[float, float]]] = {}
            if rows:
                for r in conn.execute(select(p.mark_id, p.tenor_years, p.spread)
                                      .where(p.mark_id.in_([r.mark_id for r in rows])).order_by(p.tenor_years)):
                    pts.setdefault(r.mark_id, []).append((r.tenor_years, r.spread))
        return [SpreadMark(**r._mapping, points=tuple(pts[r.mark_id])) for r in rows]
