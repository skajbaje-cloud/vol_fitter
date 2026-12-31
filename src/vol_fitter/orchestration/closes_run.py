"""Fetch and store the closing prices coupled ETFs are run from -- run by the web job queue, on the LSEG session."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from datetime import time as clock_time

import pandas as pd

from vol_fitter import config
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.parent import preceding_session
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.models import ClosesResult
from vol_fitter.rates.settle import NEW_YORK, to_market
from vol_fitter.snapshot.lseg_client import LsegClient

logger = get_logger(__name__)


def last_closed_session(timezone: str | None, now: datetime | None = None) -> date:
    """The newest session of the market whose close is out. now: machine-clock time."""
    at = to_market(now or datetime.now(), timezone or NEW_YORK)
    ready = at.time() >= clock_time.fromisoformat(config.CLOSE_READY_TIME)
    return preceding_session(timezone or NEW_YORK)(at.date() if ready else at.date() - timedelta(days=1))


def closes_of(history: pd.DataFrame, ric: str, last: date) -> dict[date, float]:
    """One name's closes up to `last` in an LSEG daily history: today's row holds the last trade until the market closes."""
    column = next((c for c in ((ric, config.CLOSE_FIELD), ric, config.CLOSE_FIELD) if c in history.columns), None)
    if column is None:
        return {}
    prices = pd.to_numeric(history[column], errors="coerce").dropna()
    return {d: float(p) for ts, p in prices.items() if (d := pd.Timestamp(ts).date()) <= last and p > 0}


def run_closes(repo: VolFitterRepository, client: LsegClient | None = None, now: datetime | None = None) -> ClosesResult:
    """The last two weeks' closes of every coupled name and its parent."""
    t0 = time.time()
    records = {n.name: n for n in repo.list_names()}
    coupled = [n for n in records.values() if n.parent_name in records]
    names = sorted({x for n in coupled for x in (n.name, n.parent_name)})
    if not names:
        raise ValueError("no name is coupled to a parent: set one on the Underlyings tab")
    last = {n: last_closed_session(records[n].timezone, now) for n in names}
    newest = max(last.values())
    ask = lambda c: c.history(names, [config.CLOSE_FIELD], newest - timedelta(days=config.CLOSE_LOOKBACK_DAYS), newest + timedelta(days=1))
    if client is None:
        with LsegClient() as opened:
            history = ask(opened)
    else:
        history = ask(client)
    stored, missing = 0, []
    for n in names:
        found = closes_of(history, n, last[n]) if history is not None else {}
        stored += repo.save_closes(records[n].name_id, found)
        if last[n] not in found:
            missing.append(n)
    if not stored:
        raise ValueError(f"LSEG gave no closing prices for {', '.join(names)}")
    if missing:
        logger.warning("no close on %s for %s", newest, ", ".join(missing))
    logger.info("stored %d closes of %d names, to %s", stored, len(names), newest)
    return ClosesResult(last_session=newest, missing=missing, n_stored=stored, duration_sec=time.time() - t0)
