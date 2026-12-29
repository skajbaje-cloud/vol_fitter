"""Plain data for American pricing in the fits. No logic here."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from vol_fitter.american.tree import ExpiryTree
from vol_fitter.div_repo.models import DivRepoError


class AmericanError(DivRepoError):
    """American pricing is asked for but something it needs is missing; the message says what to do."""


@dataclass(frozen=True, eq=False)
class PairQuotes:
    """One expiry's strikes quoted two-sided on both the call and the put."""

    expiry: date
    strike: np.ndarray
    call: np.ndarray            # mids
    put: np.ndarray
    half_width: np.ndarray      # of call minus put

    def take(self, i) -> "PairQuotes":
        return PairQuotes(self.expiry, *(a[i] for a in (self.strike, self.call, self.put, self.half_width)))


@dataclass(frozen=True, eq=False)
class ExpiryForward:
    """The market's forward at one expiry with early exercise taken out, and the tree that carries the stock to it."""

    expiry: date
    forward: float
    discount: float
    error: float                # what the quotes leave open, in price
    repo: float                 # the mark's repo, adjusted so the marked dividends give this forward
    tree: ExpiryTree


@dataclass(frozen=True, eq=False)
class AmericanSnap:
    """A snapshot repriced as American. The stored quotes and forwards aren't touched."""

    quotes: pd.DataFrame        # raw_quotes rows with IVs and greeks recomputed
    level: float                # the starting stock level the forwards imply
    expiries: dict[date, ExpiryForward]
    mark_id: int
