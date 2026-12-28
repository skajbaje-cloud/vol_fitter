"""One stored curve seen from a trade date: the zero rate to an expiry, on settlement-date time.

y(x) is the stored curve, x = years from the trade date t0: linear between points, flat beyond them.
With x(d) = (settle(d) - t0)/365, the rate that accrues from settle(t0) to settle(T) is

    z(T) = [ y(x(T)) x(T) - y(x(t0)) x(t0) ] / tau(T)

and options discount at the curve plus the marked spread, linear in tau and flat beyond its ends:

    P(T) = exp( -(z(T) + d(T)) tau(T) )
"""
from __future__ import annotations

from datetime import date
from typing import Sequence

import numpy as np

from vol_fitter.rates.models import CurvePoint
from vol_fitter.rates.settle import SettleClock


class CurveView:
    def __init__(self, points: Sequence[CurvePoint], t0: date, clock: SettleClock | None = None,
                 spread: Sequence[tuple[float, float]] = ()):
        if not points:
            raise ValueError("a curve needs at least one point")
        pts = sorted(points, key=lambda p: p.tenor_years)
        self._x = np.array([p.tenor_years for p in pts])
        self._y = np.array([p.zero_rate for p in pts])
        self._spread = sorted(spread)
        self.t0 = t0
        self.clock = clock or SettleClock()

    def y(self, x: float) -> float:
        return float(np.interp(x, self._x, self._y))

    def df_to(self, day: date) -> float:
        """Discount factor from t0 to a calendar day."""
        x = (day - self.t0).days / 365.0
        return float(np.exp(-self.y(x) * x))

    def z(self, expiry: date) -> float:
        """Zero rate from settle(t0) to settle(expiry), continuously compounded."""
        a, b = self.clock.settle(self.t0), self.clock.settle(expiry)
        if b <= a:                                   # expires today: the shortest rate, over no time
            return self.y((a - self.t0).days / 365.0)
        return float(np.log(self.df_to(a) / self.df_to(b)) / self.clock.tau(expiry, self.t0))

    def d(self, expiry: date) -> float:
        """The marked discounting spread at an expiry. No mark is an error, not zero."""
        if not self._spread:
            raise ValueError("no discounting spread is marked for this curve")
        return float(np.interp(self.clock.tau(expiry, self.t0), *zip(*self._spread)))

    def discount(self, expiry: date) -> float:
        """Discount factor for option payoffs, from settle(t0) to settle(expiry)."""
        return float(np.exp(-(self.z(expiry) + self.d(expiry)) * self.clock.tau(expiry, self.t0)))
