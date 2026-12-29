"""The fund's NAV along simulated index paths: hold the index, sell a ladder of calls, roll each at its expiry.

State per path: u, units of the index held (dividends reinvested, fee taken out), and the live tranches.
Between dates:      u *= exp(Q(t2) - Q(t1) - fee (t2 - t1))           (Q: the index's cumulative dividend yield)
At an expiry:       u -= n (S - K)^+ / S                               (cash-settled; paid by selling index)
Roll (same date):   a new tranche n = weight u, K = roll_strike S, expiring roll_days later, sold at the model's
                    conditional price C; u += n C / S                  (premium reinvested in the index)
At a surface date:  NAV = u S - sum over live tranches of n C(mark)    (after settling, before rolling)
Tranche sizes are fractions of the index holding (u), so the ladder keeps its weights as the fund grows or shrinks.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from vol_fitter.etf.paths import CallTable, ForwardSim, GridPaths
from vol_fitter.etf.grid import Carry


@dataclass(frozen=True)
class Tranche:
    weight: float                    # notional sold, as a fraction of the index holding (0.0461 for -4.61%)
    strike: float                    # strike as a fraction of today's spot
    expiry: date


@dataclass(frozen=True)
class FundRules:
    roll_days: int = 28              # a rolled call expires this many calendar days after the roll
    roll_strike: float = 1.0         # new strike / spot at the roll
    fee: float = 0.0029              # per calendar year, accrued continuously


def grid_dates(tranches: list[Tranche], rules: FundRules, surface: list[date]) -> list[date]:
    """Every tranche expiry up to the first one past the last surface date, and the surface dates."""
    last = max(surface)
    out = set(surface)
    for t in tranches:
        d = t.expiry
        while True:
            out.add(d)
            if d > last:
                break
            d += timedelta(days=rules.roll_days)
    return sorted(out)


@dataclass
class _Live:
    n: np.ndarray | float            # index units of notional, per path
    K: np.ndarray | float            # strike, per path
    expiry: date
    weight: float


@dataclass
class NavResult:
    nav0: float
    marks0: list[float]              # today's value of each starting tranche per unit notional, / spot
    surface: list[date]
    nav: np.ndarray                  # (paths, len(surface))
    log: list[dict] = field(default_factory=list)


class Fund:
    def __init__(self, nodes: list[date], paths: GridPaths, carry: Carry, sim: ForwardSim):
        self.nodes, self.paths, self.carry, self.sim = nodes, paths, carry, sim
        self.Y = paths.Y
        self.idx = {d: j for j, d in enumerate(nodes)}
        self._tables: dict[tuple[int, int], CallTable] = {}

    def spot(self, j: int) -> np.ndarray:
        return self.carry.forward(self.nodes[j]) * np.exp(self.Y[:, j])

    def table(self, j: int, j2: int) -> CallTable:
        if (j, j2) not in self._tables:
            self._tables[(j, j2)] = self.sim.table(j, j2, self.paths.h[:, j], self.paths.g[:, j])
        return self._tables[(j, j2)]

    def call(self, j: int, j2: int, K, S: np.ndarray) -> np.ndarray:
        """Value at node j, per path, of one index unit of a call struck at K expiring at node j2."""
        d, d2 = self.nodes[j], self.nodes[j2]
        growth = self.carry.forward(d2) / self.carry.forward(d)
        df = self.carry.discount(d2) / self.carry.discount(d)
        return df * S * growth * self.table(j, j2)(self.paths.h[:, j], self.paths.g[:, j], np.log(K / (S * growth)))

    def run(self, tranches: list[Tranche], rules: FundRules, surface: list[date]) -> NavResult:
        c, s0 = self.carry, self.carry.spot
        live = [_Live(t.weight, t.strike * s0, t.expiry, t.weight) for t in tranches]
        marks0 = []
        for t in live:                                          # today's marks: the paths' own unconditional prices
            j2 = self.idx[t.expiry]
            marks0.append(float(c.discount(t.expiry) * np.mean(np.maximum(self.spot(j2) - t.K, 0.0))) / s0)
        nav0 = s0 - sum(t.n * m * s0 for t, m in zip(live, marks0))
        u = np.ones(self.Y.shape[0])
        nav = np.full((len(u), len(surface)), np.nan)
        prev, last = c.asof, max(surface)
        log = []
        for j, d in enumerate(self.nodes):
            dt = (d - prev).days / 365.0
            u = u * np.exp(c.div_index(d) - c.div_index(prev) - rules.fee * dt)
            S = self.spot(j)
            expiring = [t for t in live if t.expiry == d]
            live = [t for t in live if t.expiry != d]
            paid = np.zeros_like(u)
            for t in expiring:
                paid += t.n * np.maximum(S - t.K, 0.0) / S
            u = u - paid
            row = {"date": d, "expiring": len(expiring), "paid_pct": 100 * float(np.mean(paid / u)), "premium_pct": 0.0}
            if d in surface:
                marks = sum((t.n * self.call(j, self.idx[t.expiry], t.K, S) for t in live), np.zeros_like(u))
                nav[:, surface.index(d)] = u * S - marks
                row["live_marks_pct"] = 100 * float(np.mean(marks / (u * S)))
            if d < last:
                for t in expiring:
                    d2 = d + timedelta(days=rules.roll_days)
                    K = rules.roll_strike * S
                    n = t.weight * u
                    prem = n * self.call(j, self.idx[d2], K, S)
                    u = u + prem / S
                    row["premium_pct"] += 100 * float(np.mean(prem / S / n))     # per unit notional, % of spot
                    live.append(_Live(n, K, d2, t.weight))
            row["units_mean"] = float(np.mean(u))
            log.append(row)
            prev = d
        return NavResult(nav0=nav0, marks0=marks0, surface=list(surface), nav=nav, log=log)
