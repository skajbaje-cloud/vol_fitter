"""What a coupled ETF's strategy script is written against.

A script is a plain Python file, strategies/<name>.py (GPIQ.O -> strategies/GPIQ_O.py), defining one subclass of
Strategy: the calls the fund holds now (calls, book_date), the dates it trades on (trade_dates) and what it does then
(trade). A covered-call fund starts from CoveredCall, which has the last two. The engine (vol_fitter.etf.book) runs
trade() once per trade date on every simulated parent path at once, so the Book it is handed holds numpy arrays over
paths (spot, units, equity, nav) and any notional or strike passed back may be one too.

Units: the fund holds `units` of the parent per share (1 today); options are sized in parent units per share (+ long,
- short), strikes are in the parent's dollars. Premiums are reinvested in the parent, and expiring calls are settled in
cash by selling it (European). The fee comes out of the holding daily. The fund pays its marked dividends (the engine
does it).
"""
from __future__ import annotations

import importlib.util
import inspect
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path


class StrategyError(ValueError):
    """A strategy script that can't be loaded or asks for something the engine can't do."""


@dataclass(frozen=True)
class Call:
    """A call the fund holds now."""
    weight: float                    # notional at the parent's price over the stock holding, - short (-0.0461 = 4.61% sold)
    strike: float                    # in the parent's dollars, as listed
    expiry: date


class Strategy:
    calls: list[Call] = []           # what the fund holds now; it also holds one parent unit per share
    book_date: date | None = None    # calls has every sale up to here; a later one that's missing holds the run
    fee: float = 0.0                 # expense ratio per calendar year
    surface_expiries: int = 6        # the fund's surface is read at the parent's first N monthly expiries
    drop_first_month: bool = False   # leave out a parent monthly less than a month away: no coupling to it, no surface
                                     # there. It still counts in surface_expiries
    n_paths: int = 200_000           # outer paths of the parent
    script_doc: str = ""             # the script's docstring, shown with the surface (set on loading)

    def trade_dates(self, start: date, end: date) -> list[date]:
        """Dates in (start, end] the strategy trades on. A date that isn't a session moves to the session before."""
        return []

    def trade(self, book) -> None:
        """Called on each trade date, after that day's expiring calls have settled."""


class CoveredCall(Strategy):
    """The covered-call template: sells calls on a fixed share of the holding, on a schedule, and holds them to expiry."""
    sell: float = 0.0                # each sale: calls on this fraction of the stock holding
    every: str = "week"              # "week": every Friday | "month": every third Friday
    weeks: int = 4                   # expiring on the Friday this many weeks later
    strike: float = 1.0              # as a fraction of the parent's price on the day of the sale

    def trade_dates(self, start: date, end: date) -> list[date]:
        if self.every not in ("week", "month"):
            raise StrategyError(f"every = {self.every!r} isn't known: use \"week\" or \"month\", or write trade_dates()")
        return [d for d in fridays(start, end) if self.every == "week" or 15 <= d.day <= 21]

    def trade(self, book) -> None:
        book.sell_call(notional=self.sell * book.equity, strike=self.strike * book.spot, expiry=book.friday(self.weeks))


def fridays(start: date, end: date) -> list[date]:
    """Every Friday in (start, end]."""
    d = start + timedelta(days=(4 - start.weekday()) % 7 or 7)
    out = []
    while d <= end:
        out.append(d)
        d += timedelta(days=7)
    return out


def safe_name(name: str) -> str:
    """A name as a file name: every character but letters, digits and _ becomes _ (GPIQ.O -> GPIQ_O)."""
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def script_path(name: str, folder: Path) -> Path:
    """Where a name's strategy script lives."""
    return folder / f"{safe_name(name)}.py"


def load_strategy(path: Path) -> Strategy:
    """Import the script and instantiate its one Strategy subclass."""
    if not path.is_file():
        raise StrategyError(f"no strategy script yet: write and save {path.name} on the Coupled tab")
    spec = importlib.util.spec_from_file_location(f"vol_fitter_strategy_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise StrategyError(f"{path.name}: {type(exc).__name__}: {exc}") from exc
    found = [c for _, c in inspect.getmembers(module, inspect.isclass)
             if issubclass(c, Strategy) and c.__module__ == module.__name__]
    if len(found) != 1:
        raise StrategyError(f"{path.name} must define exactly one Strategy subclass (found {len(found)})")
    strategy = found[0]()
    if not all(isinstance(c, Call) and type(c.expiry) is date for c in strategy.calls):
        raise StrategyError(f"{path.name}: calls must be a list of Call(weight, strike, date(year, month, day))")
    if strategy.book_date is not None and type(strategy.book_date) is not date:
        raise StrategyError(f"{path.name}: book_date must be date(year, month, day)")
    strategy.script_doc = inspect.cleandoc(module.__doc__ or "")
    return strategy
