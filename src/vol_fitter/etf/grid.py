"""The simulation grid: every date the fund trades on or a surface is read at, with NDX marginals and carry there.

Marginals between two monthly fits are interpolated (no weeklies in the data):
  ATM total variance sigma_atm^2 T linear in T; skew, kappa_put, kappa_call linear in T; sigmoid width w kept.
Before the first monthly the first monthly's smile is used as is (flat ATM vol from today). T is business time.
Carry here is implied: ln F and ln DF linear in calendar days between today (F = spot, DF = 1) and the monthlies, and a
holder of the index earns the discount rate, G(t) = 1 / DF(t). Coupled runs use contributed dividends and repo instead
(vol_fitter.carry.marked.MarkedCarry), through the same methods.
The index's cumulative dividend yield follows: Q(t) = ln S0 + ln G(t) - ln F(t), so a unit with dividends reinvested
grows e^{Q(t2) - Q(t1)} in units and has forward S0 G(t).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from vol_fitter.coupling.models import CouplingError

ONE_MONTH = 1 / 12                   # business years: a coupled run reads the shape of every month's move from this smile


@dataclass(frozen=True)
class MonthlyFit:
    expiry: date
    T: float                         # business years from the snapshot
    forward: float
    discount: float
    params: tuple[float, float, float, float]   # (sigma_atm, skew, kappa_put, kappa_call)
    w: float                         # sigmoid width


def interpolate_params(fits: list[MonthlyFit], T: float) -> tuple[tuple[float, float, float, float], float]:
    """Smile params at business time T from the two monthlies straddling it."""
    if T <= fits[0].T:
        return fits[0].params, fits[0].w
    for a, b in zip(fits, fits[1:]):
        if a.T < T <= b.T:
            x = (T - a.T) / (b.T - a.T)
            var = (1 - x) * a.params[0] ** 2 * a.T + x * b.params[0] ** 2 * b.T
            rest = [(1 - x) * pa + x * pb for pa, pb in zip(a.params[1:], b.params[1:])]
            if a.w != b.w:
                raise CouplingError(f"sigmoid width changes between {a.expiry} and {b.expiry}")
            return (float(np.sqrt(var / T)), *(float(v) for v in rest)), a.w
    raise CouplingError(f"T = {T:.4f} is past the last monthly ({fits[-1].expiry}, T = {fits[-1].T:.4f})")


@dataclass(frozen=True)
class Carry:
    asof: date
    spot: float
    days: np.ndarray                 # calendar days from asof: 0, then the monthlies
    ln_f: np.ndarray
    ln_df: np.ndarray

    @classmethod
    def of(cls, asof: date, spot: float, fits: list[MonthlyFit]) -> "Carry":
        days = np.array([0.0] + [(f.expiry - asof).days for f in fits])
        return cls(asof, spot, days, np.log([spot] + [f.forward for f in fits]),
                   np.log([1.0] + [f.discount for f in fits]))

    def _interp(self, y: np.ndarray, d: date) -> float:
        t = (d - self.asof).days
        if t > self.days[-1]:
            raise CouplingError(f"{d} is past the last monthly")
        return float(np.interp(t, self.days, y))

    def forward(self, d: date) -> float:
        return float(np.exp(self._interp(self.ln_f, d)))

    def discount(self, d: date) -> float:
        return float(np.exp(self._interp(self.ln_df, d)))

    def div_index(self, d: date) -> float:
        """Q(d): cumulative dividend yield, so a share with dividends reinvested grows e^{Q(d2) - Q(d1)} in units."""
        return float(np.log(self.spot) - self._interp(self.ln_df, d) - self._interp(self.ln_f, d))

    def growth(self, d: date) -> float:
        """G(d): what one unit of index, dividends reinvested, is worth forward per unit of today's spot."""
        return float(np.exp(self.div_index(d))) * self.forward(d) / self.spot
