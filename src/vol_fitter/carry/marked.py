"""A stock carried from one day's close on its contributed dividends and repo, over SOFR and the marked discounting spread.

    G(T) = exp((z(T) + repo) tau(T))        what a holder's stock, dividends reinvested, grows to
    F(T) = G(T) (S - sum_{ex <= T} D / G(ex))
    P(T) = exp(-(z(T) + spread(T)) tau(T))

tau runs between settlement dates (rates.settle), as in the American fits.
"""
from __future__ import annotations

from datetime import date, datetime, time

import numpy as np

from vol_fitter import config
from vol_fitter.carry.models import CarryMark
from vol_fitter.db.models import NameRecord
from vol_fitter.rates.curve_view import CurveView
from vol_fitter.rates.market import NoCurveError, snap_rates
from vol_fitter.rates.settle import NEW_YORK, from_market


class CarryError(ValueError):
    """Something the forwards need isn't marked; the message says what and where."""


class MarkedCarry:
    """The same calls as etf.grid.Carry: asof, spot, forward, discount, growth and div_index, on any date."""
    def __init__(self, view: CurveView, spot: float, mark: CarryMark):
        self.view, self.spot, self.mark = view, spot, mark
        self.asof = view.t0
        self.divs = tuple((d.ex_date, d.amount) for d in mark.divs if d.ex_date > self.asof and d.amount > 0)
        self._pv = [(ex, cash / self.growth(ex)) for ex, cash in self.divs]

    def at_spot(self, spot: float) -> "MarkedCarry":
        return MarkedCarry(self.view, spot, self.mark)

    def growth(self, d: date) -> float:
        return float(np.exp((self.view.z(d) + self.mark.repo) * self.view.clock.tau(d, self.asof)))

    def discount(self, d: date) -> float:
        return self.view.discount(d)

    def forward(self, d: date) -> float:
        return self.growth(d) * (self.spot - self._paid(d))

    def div_index(self, d: date) -> float:
        """Q(d): dividends reinvested, a share grows to e^{Q(d2) - Q(d1)} shares between two dates."""
        return float(-np.log(1.0 - self._paid(d) / self.spot))

    def _paid(self, d: date) -> float:
        return sum(pv for ex, pv in self._pv if ex <= d)


def marked_carry(repo, rec: NameRecord, close: date, spot: float) -> MarkedCarry:
    """rec's carry from the close of `close`: its latest contribution, on the curve and spread in force at the end of that day."""
    if not rec.currency:
        raise CarryError(f"{rec.name} needs a currency: set it on the Underlyings tab")
    marks = repo.list_carry_marks(rec.name_id, limit=1)
    if not marks:
        raise CarryError(f"no dividends and repo are contributed for {rec.name}: contribute them on the Dividends tab")
    end_of_day = from_market(datetime.combine(close, time.fromisoformat(config.DAILY_CURVE_TIME)), rec.timezone or NEW_YORK)
    try:
        rates = snap_rates(repo, rec.currency, end_of_day)
    except NoCurveError as exc:
        raise CarryError(str(exc)) from exc
    if rates.mark is None:
        raise CarryError(f"no {rec.currency} discounting spread is marked by {close}: mark it on the Rates tab")
    return MarkedCarry(rates.view, spot, marks[0])
