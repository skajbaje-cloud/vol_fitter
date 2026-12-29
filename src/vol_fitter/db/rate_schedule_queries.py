"""Rate curve schedule (rate_curve_slots, rate_curve_runs), mixed into VolFitterRepository.

Curves are handed out as ScheduleEntry / ScheduleRun with the curve_id in name_id, so the scheduler's clock
arithmetic works on them unchanged.
"""
from __future__ import annotations

from datetime import datetime, time, timezone

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from vol_fitter.db.schema_rates import rate_curve_runs, rate_curve_slots, rate_curves
from vol_fitter.scheduling.models import ScheduleEntry, ScheduleRun


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RateScheduleQueriesMixin:
    """Needs self.engine and list_rate_curves from VolFitterRepository."""

    def list_rate_schedules(self) -> list[ScheduleEntry]:
        s = rate_curve_slots.c
        times: dict[int, list[time]] = {}
        with self.engine.connect() as conn:
            for r in conn.execute(select(s.curve_id, s.local_time).order_by(s.local_time)):
                times.setdefault(r.curve_id, []).append(r.local_time)
        return [ScheduleEntry(name_id=c.curve_id, name=c.name, timezone=c.timezone, days=c.days, enabled=c.enabled,
                              times=tuple(times.get(c.curve_id, ()))) for c in self.list_rate_curves()]

    def replace_rate_schedule(self, curve_id: int, times: list[time], days: int, enabled: bool) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(rate_curves).where(rate_curves.c.curve_id == curve_id).values(days=days, enabled=enabled))
            conn.execute(delete(rate_curve_slots).where(rate_curve_slots.c.curve_id == curve_id))
            if times:
                conn.execute(insert(rate_curve_slots), [{"curve_id": curve_id, "local_time": t} for t in times])

    def insert_rate_run(self, curve_id: int, scheduled_for_utc: datetime, local_label: str, status: str,
                        reason: str | None = None) -> int | None:
        """Claim a firing: the new run's id, or None if that (curve, instant) was already recorded."""
        try:
            with self.engine.begin() as conn:
                return conn.execute(insert(rate_curve_runs).values(
                    curve_id=curve_id, scheduled_for_utc=scheduled_for_utc, local_label=local_label, status=status,
                    reason=reason, created_ts=_utcnow())).inserted_primary_key[0]
        except IntegrityError:
            return None

    def update_rate_run(self, run_id: int, **fields) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(rate_curve_runs).where(rate_curve_runs.c.id == run_id).values(**fields))

    def open_rate_runs(self) -> list[ScheduleRun]:
        return self._rate_runs(rate_curve_runs.c.status == "queued", None)

    def recent_rate_runs(self, limit: int = 20) -> list[ScheduleRun]:
        return self._rate_runs(None, limit)

    def _rate_runs(self, where, limit: int | None) -> list[ScheduleRun]:
        r = rate_curve_runs.c
        q = select(rate_curve_runs, rate_curves.c.currency, rate_curves.c.label).join(
            rate_curves, rate_curves.c.curve_id == r.curve_id).order_by(r.scheduled_for_utc.desc(), r.id.desc())
        if where is not None:
            q = q.where(where)
        if limit:
            q = q.limit(limit)
        with self.engine.connect() as conn:
            return [ScheduleRun(id=x.id, name_id=x.curve_id, name=f"{x.currency} {x.label}", scheduled_for_utc=x.scheduled_for_utc,
                                local_label=x.local_label, status=x.status, job_id=x.job_id, reason=x.reason)
                    for x in conn.execute(q)]
