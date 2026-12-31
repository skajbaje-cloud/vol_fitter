"""A name's div repo on one date: its currency's discount curve, its repo curve and its dividends.

Rates are zero rates by ACT/365 tenor, continuously compounded, linear between points and flat beyond them.
    drift   b(t) = r(t) + repo(t)
    forward F(T) = S e^{b(T)T} - sum_{asof < t_i <= T} D_i e^{b(T)T - b(t_i)t_i}
    DF(T)        = e^{-r(T)T}
T here is calendar time, (date - asof) / 365, not the business time the vols use.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

FORWARD_SOURCES = ("implied", "div_repo", "american", "marked")


class DivRepoError(ValueError):
    pass


@dataclass(frozen=True)
class Curve:
    tenors: tuple[float, ...]
    rates: tuple[float, ...]
    version_id: int | None = None

    @classmethod
    def zero(cls) -> "Curve":
        return cls((0.0,), (0.0,))

    @classmethod
    def of(cls, rows: list[dict], version_id: int | None = None) -> "Curve":
        rows = sorted(rows, key=lambda r: r["tenor_years"])
        if not rows:
            return cls.zero()
        return cls(tuple(float(r["tenor_years"]) for r in rows), tuple(float(r["rate"]) for r in rows), version_id)

    def at(self, t) -> np.ndarray:
        return np.interp(np.asarray(t, dtype=float), self.tenors, self.rates)


@dataclass(frozen=True)
class Div:
    ex_date: date
    amount: float
    kind: str = "announced"         # announced | projected


@dataclass(frozen=True)
class DivRepo:
    asof: date
    currency: str
    discount: Curve
    repo: Curve
    divs: tuple[Div, ...]
    divs_version_id: int | None = None

    def tau(self, d) -> np.ndarray:
        """Calendar years from asof, ACT/365."""
        days = (np.asarray(d, dtype="datetime64[D]") - np.datetime64(self.asof, "D")).astype(float)
        return days / 365.0

    def drift(self, t) -> np.ndarray:
        return self.discount.at(t) + self.repo.at(t)

    def discount_factor(self, expiries) -> np.ndarray:
        t = self.tau(expiries)
        return np.exp(-self.discount.at(t) * t)

    def forward(self, spot: float, expiries) -> np.ndarray:
        T = np.atleast_1d(self.tau(expiries))
        growth = np.exp(self.drift(T) * T)
        out = spot * growth
        for d in self.divs:
            ti = float(self.tau(d.ex_date))
            if ti <= 0:                         # already gone ex
                continue
            out = out - np.where(ti <= T, d.amount * growth / np.exp(float(self.drift(ti)) * ti), 0.0)
        return out
