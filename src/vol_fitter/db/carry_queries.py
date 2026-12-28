"""Dividends and repo the user has contributed, by name. A stored mark is never changed."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import insert, select

from vol_fitter.carry.models import CarryMark, MarkedDiv
from vol_fitter.db.schema_carry import carry_mark_divs, carry_marks

_COLS = ("mark_id", "name_id", "snapshot_ts", "curve_snap_id", "discount_mark_id", "level", "repo", "started_from", "entered_ts", "note")
_DIV_COLS = ("ex_date", "amount", "kind", "lseg_ex_date", "lseg_amount", "edited")


class CarryQueriesMixin:
    """Needs self.engine from VolFitterRepository."""

    def save_carry_mark(self, mark: CarryMark) -> int:
        """Dividends and repo together, or nothing."""
        values = {k: getattr(mark, k) for k in _COLS if k != "mark_id"}
        values["entered_ts"] = mark.entered_ts or datetime.now().replace(microsecond=0)
        with self.engine.begin() as conn:
            mark_id = conn.execute(insert(carry_marks).values(**values)).inserted_primary_key[0]
            if mark.divs:
                conn.execute(insert(carry_mark_divs), [{"mark_id": mark_id, **{k: getattr(d, k) for k in _DIV_COLS}} for d in mark.divs])
        return int(mark_id)

    def list_carry_marks(self, name_id: int, limit: int = 100) -> list[CarryMark]:
        """The one for the newest snap comes first."""
        return self._carry_marks(name_id, limit)

    def carry_mark_in_force(self, name_id: int, snapshot_ts: datetime) -> CarryMark | None:
        found = self._carry_marks(name_id, 1, carry_marks.c.snapshot_ts <= snapshot_ts)
        return found[0] if found else None

    def _carry_marks(self, name_id: int, limit: int, *where) -> list[CarryMark]:
        m, d = carry_marks.c, carry_mark_divs.c
        q = (select(*[m[k] for k in _COLS]).where(m.name_id == name_id, *where)
             .order_by(m.snapshot_ts.desc(), m.mark_id.desc()).limit(limit))
        with self.engine.connect() as conn:
            rows = conn.execute(q).all()
            divs: dict[int, list[MarkedDiv]] = {r.mark_id: [] for r in rows}
            if rows:
                for r in conn.execute(select(d.mark_id, *[d[k] for k in _DIV_COLS]).where(d.mark_id.in_(list(divs))).order_by(d.ex_date, d.id)):
                    divs[r.mark_id].append(MarkedDiv(*(getattr(r, k) for k in _DIV_COLS)))
        return [CarryMark(**r._mapping, divs=tuple(divs[r.mark_id])) for r in rows]
