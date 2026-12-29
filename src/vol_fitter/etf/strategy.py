"""What a coupled ETF's strategy script is written against.

A script is a plain Python file, strategies/<name>.py (GPIQ.O -> strategies/GPIQ_O.py), defining one subclass of
Strategy: the book today (portfolio), the dates it trades on (trade_dates) and what it does then (trade). The engine
(vol_fitter.etf.book) runs trade() once per trade date on every simulated parent path at once, so the Book it is handed
holds numpy arrays over paths (spot, units, equity, nav) and any notional or strike passed back may be one too.

Units: the fund holds `units` of the parent index per share (1 today); options are sized in index units per share
(+ long, - short), strikes are index levels. Premiums are reinvested in the index, and expiring calls are settled in
cash by selling it (European). The fee comes out of the holding daily. A name on its div repo forward pays its marked
dividends (the engine does it); otherwise nothing is distributed unless trade() calls book.distribute().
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
    """A call in today's book. units: index units per share, - short (-0.0461 = short on 4.61% of the holding)."""
    units: float
    strike: float                    # as a fraction of today's spot
    expiry: date


class Strategy:
    fee: float = 0.0                 # expense ratio per calendar year
    surface_expiries: int = 6        # the fund's surface is read at the parent's first N monthly expiries
    price: float | None = None       # the fund's price per share today; forwards scale to it (None: index units)
    n_paths: int = 200_000           # outer paths of the parent
    script_doc: str = ""             # the script's docstring, shown with the surface (set on loading)

    def portfolio(self) -> list[Call]:
        """Today's options; the fund also holds one index unit per share."""
        return []

    def trade_dates(self, start: date, end: date) -> list[date]:
        """Dates in (start, end] the strategy trades on. A date that isn't a session moves to the session before."""
        return []

    def trade(self, book) -> None:
        """Called on each trade date, after that day's expiring calls have settled."""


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
        raise StrategyError(f"no strategy script at {path}")
    spec = importlib.util.spec_from_file_location(f"vol_fitter_strategy_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise StrategyError(f"{path.name}: {type(exc).__name__}: {exc}") from exc
    found = [c for _, c in inspect.getmembers(module, inspect.isclass)
             if issubclass(c, Strategy) and c is not Strategy and c.__module__ == module.__name__]
    if len(found) != 1:
        raise StrategyError(f"{path.name} must define exactly one Strategy subclass (found {len(found)})")
    strategy = found[0]()
    strategy.script_doc = inspect.cleandoc(module.__doc__ or "")
    return strategy
