"""Run a Strategy on the parent's simulated paths: the fund's NAV per path at every surface date.

Two passes. A dry run on one path (the forward, no option values) collects the dates the fund needs: its trade dates
and the expiry of every call it holds or sells. Expiries must therefore follow from the dates alone, never from the
path. Those dates become the nodes of the parent paths and conditional call tables (vol_fitter.etf.paths). Then the
real run steps through the nodes on every path at once:
    accrue    u *= exp(Q(d) - Q(prev) - fee dt)            (Q: the index's cumulative dividend yield)
    pay       u *= 1 - D / E[NAV]                          (the fund's marked dividends going ex today, if given)
    settle    u += sum n (S - K)^+ / S                     (calls expiring today; n < 0 for a short)
    surface   NAV = u S + sum n C                          (surface dates: live calls at the model's conditional value)
    trade     strategy.trade(book)                         (trade dates before the last surface date)
Trading at the model's price leaves NAV unchanged on the day, so the order of surface and trade doesn't matter.
Marked dividends are cash per share in the fund's own price, D nav0 / price in index units. Each is paid as the same
fraction of the fund on every path, D over the fund's expected NAV that day, so the mean payment is D and the forward
is the cash dividend's, but a path that has crashed pays less and NAV stays positive (a fixed cash amount on every
path drives the worst of 200,000 paths below zero within months).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from vol_fitter.etf.grid import Carry
from vol_fitter.etf.nav import Fund
from vol_fitter.etf.strategy import Strategy, StrategyError


@dataclass
class Position:
    units: np.ndarray | float        # index units per share, + long, - short
    strike: np.ndarray | float       # index level
    expiry: date
    opened: date | None = None       # None: in today's book


class DryPricer:
    """One path at the forward, every option worth nothing: enough to find the dates."""
    n_paths = 1

    def __init__(self, carry: Carry):
        self.carry = carry

    def spot(self, d: date) -> np.ndarray:
        return np.array([self.carry.forward(d)])

    def call(self, d: date, expiry: date, K, S: np.ndarray) -> np.ndarray:
        return np.zeros_like(S)


class FundPricer:
    """The parent's grid paths and conditional call tables, addressed by date."""
    def __init__(self, fund: Fund):
        self.fund = fund
        self.idx = {d: j for j, d in enumerate(fund.nodes)}
        self.n_paths = fund.Y.shape[0]

    def _j(self, d: date) -> int:
        if d not in self.idx:
            raise StrategyError(f"{d} isn't on the simulation grid: expiries must follow from the dates alone")
        return self.idx[d]

    def spot(self, d: date) -> np.ndarray:
        return self.fund.spot(self._j(d))

    def call(self, d: date, expiry: date, K, S: np.ndarray) -> np.ndarray:
        return self.fund.call(self._j(d), self._j(expiry), np.broadcast_to(K, S.shape), S)


class Book:
    """The fund on one date across every path: what Strategy.trade() reads and changes."""

    def __init__(self, run: "_Run", d: date):
        self._run, self.date = run, d
        self.spot = run.pricer.spot(d)
        self._nav = None

    @property
    def units(self) -> np.ndarray:
        """Index units held per share."""
        return self._run.u

    @property
    def equity(self) -> np.ndarray:
        """Value of the index holding per share."""
        return self._run.u * self.spot

    @property
    def nav(self) -> np.ndarray:
        """Equity plus the live calls at the model's value (costs a call table per live expiry)."""
        if self._nav is None:
            self._nav = self.equity + self._run.marks(self.date, self.spot)
        return self._nav

    @property
    def options(self) -> list[Position]:
        return list(self._run.live)

    def sell_call(self, notional, strike, expiry: date) -> None:
        """Sell calls on `notional` of the index (per share), struck at `strike` (an index level)."""
        self.trade_call(-np.asarray(notional, float), strike, expiry)

    def buy_call(self, notional, strike, expiry: date) -> None:
        self.trade_call(np.asarray(notional, float), strike, expiry)

    def trade_call(self, notional, strike, expiry: date) -> None:
        """notional > 0 buys, < 0 sells; the premium comes out of (or goes into) the index holding."""
        expiry = self.session(expiry)
        if expiry <= self.date:
            raise StrategyError(f"{self.date}: a call expiring {expiry} isn't in the future")
        n = notional / self.spot
        value = n * self._run.pricer.call(self.date, expiry, strike, self.spot)
        self._run.u = self._run.u - value / self.spot
        self._run.live.append(Position(n, strike, expiry, self.date))
        self._run.expiries.add(expiry)
        row = self._run.row
        row["traded_pct"] = row.get("traded_pct", 0.0) + 100 * float(np.mean(notional / self.equity))
        row["premium_pct"] = row.get("premium_pct", 0.0) - 100 * float(np.mean(value / self.equity))
        self._nav = None

    def distribute(self, cash) -> None:
        """Pay `cash` per share out of the fund, selling index units."""
        self._run.u = self._run.u - np.asarray(cash, float) / self.spot
        row = self._run.row
        row["distributed_pct"] = row.get("distributed_pct", 0.0) + 100 * float(np.mean(cash / self.equity))
        self._nav = None

    def session(self, d: date) -> date:
        """d, or the session before it if the market is shut."""
        return self._run.session(d)

    def friday(self, weeks: int = 0) -> date:
        """The Friday of this date's week, `weeks` weeks on, moved back to a session if it's a holiday."""
        return self.session(self.date - timedelta(days=self.date.weekday()) + timedelta(days=4 + 7 * weeks))

    def note(self, **values) -> None:
        """Record path means in the trade log, e.g. book.note(cover=...)."""
        self._run.row.update({k: float(np.mean(v)) for k, v in values.items()})


@dataclass
class StrategyRun:
    nav0: float                      # today's NAV per share, index units
    start: list[dict]                # today's book: units, strike, expiry, value per share
    surface: list[date]
    nav: np.ndarray                  # (paths, len(surface))
    log: list[dict] = field(default_factory=list)
    price: float | None = None       # the fund's price today the run is scaled to (None: index units)
    payouts: list[tuple[date, float]] = field(default_factory=list)   # marked dividends paid, index units per share

    @property
    def scale(self) -> float:
        return 1.0 if self.price is None else self.price / self.nav0


class _Run:
    def __init__(self, strategy: Strategy, pricer, carry: Carry, session, payouts: dict[date, float] | None = None):
        self.strategy, self.pricer, self.carry, self.session = strategy, pricer, carry, session
        self.payouts = payouts or {}         # ex session -> fraction of the fund paid out
        self.u = np.ones(pricer.n_paths)
        self.live: list[Position] = []
        self.expiries: set[date] = set()     # every expiry traded, for the dry run
        self.row: dict = {}

    def marks(self, d: date, S: np.ndarray) -> np.ndarray:
        return sum((p.units * self.pricer.call(d, p.expiry, p.strike, S) for p in self.live), np.zeros_like(S))

    def step(self, nodes: list[date], trade_dates: set[date], surface: list[date]) -> tuple[np.ndarray, list[dict]]:
        nav = np.full((len(self.u), len(surface)), np.nan)
        prev, log, fee = self.carry.asof, [], self.strategy.fee
        for d in nodes:
            self.u = self.u * np.exp(self.carry.div_index(d) - self.carry.div_index(prev) - fee * (d - prev).days / 365.0)
            S = self.pricer.spot(d)
            self.row = {"date": d, "trade": d in trade_dates}
            if d in self.payouts:
                self.row["distributed_pct"] = 100 * self.payouts[d]
                self.u = self.u * (1.0 - self.payouts[d])
            expiring = [p for p in self.live if p.expiry == d]
            self.live = [p for p in self.live if p.expiry != d]
            paid = sum((p.units * np.maximum(S - p.strike, 0.0) for p in expiring), np.zeros_like(S))
            self.row["settled_pct"] = 100 * float(np.mean(paid / (self.u * S)))
            self.u = self.u + paid / S
            if d in surface:
                nav[:, surface.index(d)] = self.u * S + self.marks(d, S)
            if d in trade_dates:
                self.strategy.trade(Book(self, d))
            self.row.update(live=len(self.live), units_mean=float(np.mean(self.u)))
            log.append(self.row)
            prev = d
        return nav, log


def _start(strategy: Strategy, carry: Carry, session) -> list[Position]:
    out = []
    for c in strategy.portfolio():
        expiry = session(c.expiry)
        if expiry <= carry.asof:
            raise StrategyError(f"today's book has a call expiring {c.expiry}, on or before {carry.asof}")
        out.append(Position(float(c.units), float(c.strike) * carry.spot, expiry))
    return out


def trade_dates(strategy: Strategy, asof: date, surface: list[date], session) -> list[date]:
    """The strategy's trade dates moved to sessions, strictly between today and the last surface date."""
    last = max(surface)
    moved = {session(d) for d in strategy.trade_dates(asof, last)}
    return sorted(d for d in moved if asof < d < last)


def ex_sessions(distributions, asof: date, surface: list[date], session) -> dict[date, float]:
    """{session: cash} for the dividends going ex in (asof, last surface date], moved to sessions."""
    out: dict[date, float] = {}
    for d, cash in distributions:
        s = session(d)
        if asof < s <= max(surface):
            out[s] = out.get(s, 0.0) + float(cash)
    return out


def dates_needed(strategy: Strategy, carry: Carry, surface: list[date], session,
                 distributions=()) -> tuple[list[date], list[date]]:
    """(trade dates, every node): a dry run on the forward path records the expiry of every call it touches; the
    marked dividends' ex-dates are nodes too."""
    trades = trade_dates(strategy, carry.asof, surface, session)
    ex = set(ex_sessions(distributions, carry.asof, surface, session))
    run = _Run(strategy, DryPricer(carry), carry, session)
    run.live = _start(strategy, carry, session)
    run.expiries = {p.expiry for p in run.live}
    run.step(sorted(set(trades) | set(surface) | run.expiries | ex), set(trades), list(surface))
    return trades, sorted(set(trades) | set(surface) | run.expiries | ex)


def run_strategy(strategy: Strategy, fund: Fund, carry: Carry, trades: list[date], surface: list[date],
                 session, distributions=(), price: float | None = None) -> StrategyRun:
    """distributions: (ex-date, cash per share) in the fund's price `price` (default: the script's own)."""
    price = strategy.price if price is None else price
    cash = ex_sessions(distributions, carry.asof, surface, session)
    if cash and price is None:
        raise StrategyError("dividends to pay need the fund's price today")
    pricer = FundPricer(fund)
    run = _Run(strategy, pricer, carry, session)
    run.live = _start(strategy, carry, session)
    start = []
    for p in run.live:
        value = carry.discount(p.expiry) * float(np.mean(np.maximum(pricer.spot(p.expiry) - p.strike, 0.0)))
        start.append({"units": p.units, "strike": p.strike, "strike_pct": 100 * p.strike / carry.spot,
                      "expiry": p.expiry, "value_pct": 100 * p.units * value / carry.spot})
    nav0 = carry.spot * (1 + sum(s["value_pct"] for s in start) / 100)
    paid = sorted((d, c * nav0 / price) for d, c in cash.items())
    run.payouts = {d: D / expected_nav(nav0, paid[:i], carry, strategy.fee, d) for i, (d, D) in enumerate(paid)}
    if any(q >= 1.0 for q in run.payouts.values()):
        raise StrategyError("a marked dividend is at least the fund's expected NAV on its ex-date")
    nav, log = run.step(list(fund.nodes), set(trades), list(surface))
    return StrategyRun(nav0=nav0, start=start, surface=list(surface), nav=nav, log=log, price=price, payouts=paid)


def expected_nav(nav0: float, payouts, carry: Carry, fee: float, d: date, ex_today: bool = False) -> float:
    """The fund's expected NAV at d (index units): today's NAV and less each dividend paid, grown as a holder of the
    index grows less the fee. Options traded at the model's prices don't change it. ex_today: after the dividends
    going ex on d (else before)."""
    def grow(a, b):
        return carry.growth(b) / carry.growth(a) * np.exp(-fee * (b - a).days / 365.0)
    return nav0 * grow(carry.asof, d) - sum(D * grow(t, d) for t, D in payouts if t < d or (ex_today and t == d))
