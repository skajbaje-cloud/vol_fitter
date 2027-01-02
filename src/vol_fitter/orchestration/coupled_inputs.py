"""Read and check everything a coupled ETF's run starts from.

Both names start from the last session they share a stored close for. The parent fit gives smile parameters only; its
forwards, the fund's, and their discounting come from the dividends and repo contributed for each and the rate curve,
from that close. What's missing is listed in holds: the console shows it and the run stops on it, nothing is filled in.
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from vol_fitter import config
from vol_fitter.carry.marked import CarryError, marked_carry
from vol_fitter.coupling.models import CouplingError
from vol_fitter.db.models import NameRecord
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.book import dates_needed
from vol_fitter.etf.dates import check_calls, missing_sales
from vol_fitter.etf.grid import ONE_MONTH, MonthlyFit
from vol_fitter.etf.parent import parent_months, preceding_session, usable_months
from vol_fitter.etf.strategy import StrategyError, load_strategy, script_path
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.closes_run import last_closed_session
from vol_fitter.orchestration.models import CoupledInputs
from vol_fitter.pricing.business_time import market_today, year_fraction

logger = get_logger(__name__)


def coupled_inputs(repo: VolFitterRepository, rec: NameRecord, parent_ts: datetime | None = None) -> CoupledInputs:
    """parent_ts: the parent fit to couple to (None: its newest)."""
    x = CoupledInputs(rec, parent=repo.get_name(rec.parent_name) if rec.parent_name else None)
    if x.parent is None:
        x.holds.append(f"{rec.name} isn't coupled to a parent: set it on the Underlyings tab")
        return x
    for step in (_script, _closes, _parent_fit, _calls, _carry, _dates):
        try:
            step(repo, x, parent_ts)
        except (StrategyError, CouplingError, CarryError) as exc:
            x.holds.append(str(exc))
        except Exception as exc:                 # a script can fail in any way; it mustn't take the other funds down
            logger.exception("%s: %s failed", rec.name, step.__name__)
            x.holds.append(f"{type(exc).__name__}: {exc}")
    return x


def _script(repo, x: CoupledInputs, _) -> None:
    x.strategy = load_strategy(script_path(x.rec.name, config.STRATEGY_DIR))


def _closes(repo, x: CoupledInputs, _) -> None:
    x.last_session = last_closed_session(x.parent.timezone)
    fund, parent = repo.list_closes(x.rec.name_id), repo.list_closes(x.parent.name_id)
    shared = fund.keys() & parent.keys()
    if not shared:
        raise CouplingError(f"no day has a stored close for both {x.rec.name} and {x.parent.name}: get closes")
    x.close_date = max(shared)
    x.fund_close, x.parent_close = fund[x.close_date], parent[x.close_date]
    if x.close_date < x.last_session:
        x.notes.append(f"the {x.last_session} close is out: get closes to start from it")


def _parent_fit(repo, x: CoupledInputs, parent_ts: datetime | None) -> None:
    ts = parent_ts or next(iter(repo.list_fitted_snapshots(x.parent.name_id, limit=1)), None)
    fits = repo.fetch_maturity_params(x.parent.name_id, ts) if ts else pd.DataFrame()
    if fits.empty or fits["fit_status"].isna().all():
        raise CouplingError(f"{x.parent.name} has no fit" + (f" at {ts}" if ts else " yet"))
    x.parent_ts = pd.Timestamp(ts).to_pydatetime()
    if x.close_date:
        x.months = parent_months(fits, repo.fetch_fit_spreads(x.parent.name_id, ts), x.parent.timezone, x.close_date)


def _calls(repo, x: CoupledInputs, _) -> None:
    if x.strategy is None or x.close_date is None:
        return
    session = preceding_session(x.parent.timezone)
    check_calls(x.strategy, x.close_date, market_today(x.parent.timezone), x.parent_close, session)
    x.missing = missing_sales(x.strategy, x.close_date, session)
    if x.missing:
        raise StrategyError(f"missing the sale of {', '.join(map(str, x.missing))}: add its calls to the script and move book_date on")


def _carry(repo, x: CoupledInputs, _) -> None:
    if x.close_date is None:
        return
    x.parent_carry = marked_carry(repo, x.parent, x.close_date, x.parent_close)
    x.fund_carry = marked_carry(repo, x.rec, x.close_date, x.fund_close)


def _within_a_month(x: CoupledInputs) -> list[date]:
    days = [m.expiry for m in x.months]
    return [d for d, t in zip(days, year_fraction(x.close_date, days, x.parent.timezone)) if t < ONE_MONTH] if days else []


def _dates(repo, x: CoupledInputs, _) -> None:
    """The dates to simulate, and the parent's monthlies as far as they are needed: the smiles as fitted, on the close."""
    if x.holds:
        return
    parent, carry, need = x.parent.name, x.parent_carry, x.strategy.surface_expiries
    near = _within_a_month(x) if x.strategy.drop_first_month else []
    if near:
        x.notes.append(f"{', '.join(map(str, near))} is left out (drop_first_month): the coupling starts at the monthly after it")
        need -= len(near)
        if need < 1:
            raise StrategyError("surface_expiries leaves no expiry once the first month is dropped: raise it")
    months, then = usable_months([m for m in x.months if m.expiry not in near])
    if len(months) < need:
        raise CouplingError(f"needs {need} monthlies in a row from {parent}'s fit and has {len(months)}: {then}")
    x.surface = [m.expiry for m in months[:need]]
    x.trades, x.nodes = dates_needed(x.strategy, carry, x.surface, preceding_session(x.parent.timezone), x.fund_carry.divs)
    past = next((i for i, m in enumerate(months) if m.expiry >= x.nodes[-1]), None)
    if past is None:
        raise CouplingError(f"its calls run to {x.nodes[-1]}, past {parent}'s last usable monthly {months[-1].expiry}: {then}")
    used = months[:past + 1]
    T = year_fraction(x.close_date, [m.expiry for m in used], x.parent.timezone)
    x.fits = [MonthlyFit(m.expiry, float(t), carry.forward(m.expiry), carry.discount(m.expiry), m.params, m.w)
              for m, t in zip(used, T)]
