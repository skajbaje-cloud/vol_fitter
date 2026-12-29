"""Scheduled rate curve snaps. The scheduler calls this before it fires names, so an option snap due at the
same minute finds the curve taken just before it (rate jobs also go ahead of waiting snaps in the queue)."""
from __future__ import annotations

from datetime import datetime, timedelta

from vol_fitter.logging_setup import get_logger
from vol_fitter.scheduling.clock import firings_between

logger = get_logger(__name__)


class RateFirer:
    def __init__(self, job_queue, grace: timedelta):
        self.jobs = job_queue
        self.grace = grace

    def record_missed(self, repo, since: datetime, until: datetime) -> int:
        n = 0
        for entry in repo.list_rate_schedules():
            if entry.enabled:
                for f in firings_between(entry, since, until):
                    n += repo.insert_rate_run(f.name_id, f.fire_utc, f.local_label, "missed",
                                              reason="server was not running at the scheduled time") is not None
        return n

    def fire_due(self, repo, now: datetime) -> int:
        queued = 0
        for entry in repo.list_rate_schedules():
            if entry.enabled:
                for f in firings_between(entry, now - self.grace, now):
                    queued += self._fire(repo, f)
        return queued

    def _fire(self, repo, f) -> int:
        if self.jobs.has_live("rates", f.name):
            repo.insert_rate_run(f.name_id, f.fire_utc, f.local_label, "skipped_busy",
                                 reason="this curve was already being read from LSEG")
            return 0
        run_id = repo.insert_rate_run(f.name_id, f.fire_utc, f.local_label, "queued")
        if run_id is None:
            return 0                                   # already claimed by an earlier tick
        job = self.jobs.submit("rates", f.name, {"curve_id": f.name_id, "mode": "snap", "origin": "schedule"}, origin="schedule")
        repo.update_rate_run(run_id, job_id=job.id)
        logger.info("scheduled snap of %s (%s) queued as job %d", f.name, f.local_label, job.id)
        return 1

    def reconcile(self, repo, now: datetime) -> None:
        """Copy finished jobs' outcomes onto their runs. A curve that can't be used counts as failed."""
        for run in repo.open_rate_runs():
            job = self.jobs.get(run.job_id) if run.job_id is not None else None
            if job is None:
                if now - run.scheduled_for_utc > self.grace:
                    repo.update_rate_run(run.id, status="failed", reason="server restarted before the job reported back")
            elif job.status == "failed":
                repo.update_rate_run(run.id, status="failed", reason=(job.error or "")[:255] or None)
            elif job.status == "done":
                ok = getattr(job.result, "status", "ok") == "ok"
                repo.update_rate_run(run.id, status="done" if ok else "failed",
                                     reason=None if ok else f"{job.result.status}: {job.result.reason}"[:255])
