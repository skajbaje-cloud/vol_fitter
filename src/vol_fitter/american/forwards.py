"""The forward call and put quotes imply at each expiry once early exercise is taken out of American prices.

    F = weighted median over the strikes nearest the money of  K + [(C - x_call) - (P - x_put)] / P(T)

x is the early-exercise value on the tree at the out-of-the-money side's vol. It depends on where the stock is carried
to, so the tree is set up on the forward itself: the marked dividends, with the marked repo moved at each expiry until
they give F, and F is measured again until it stops moving. The marks therefore matter only through early exercise.

    L minimises sum_j ((F_mark(T_j) - F_j) / e_j)^2,   F_mark(T) = G(T) (L - PV of dividends to T)    starting level

L comes from the forwards, not the stored spot, which can lag the option quotes.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.american.models import ExpiryForward, PairQuotes
from vol_fitter.american.tree import ExpiryTree
from vol_fitter.american.vols import AmericanVols
from vol_fitter.logging_setup import get_logger
from vol_fitter.rates.curve_view import CurveView

logger = get_logger(__name__)


def pair_quotes(quotes: pd.DataFrame) -> list[PairQuotes]:
    """By expiry, for expiries with enough pairs to read a forward."""
    q = quotes[(quotes["bid"] > 0) & (quotes["ask"] > quotes["bid"])]
    side = lambda c: q.loc[q["is_call"].astype(bool) == c, ["expiry_date", "strike", "bid", "ask"]]
    p = side(True).merge(side(False), on=["expiry_date", "strike"], suffixes=("_c", "_p")).sort_values(["expiry_date", "strike"])
    return [PairQuotes(pd.Timestamp(e).date(), g["strike"].to_numpy(float), ((g["bid_c"] + g["ask_c"]) / 2).to_numpy(float),
                       ((g["bid_p"] + g["ask_p"]) / 2).to_numpy(float), ((g["ask_c"] - g["bid_c"] + g["ask_p"] - g["bid_p"]) / 2).to_numpy(float))
            for e, g in p.groupby("expiry_date") if len(g) >= config.AMERICAN_MIN_PAIRS]


class ForwardSolver:
    def __init__(self, view: CurveView, divs: Sequence[tuple[date, float]], repo: float, T: dict[date, float]):
        """divs: (ex-date, amount). T: each expiry's stored business time, the option's life on the day it expires."""
        self.view, self.repo, self.T = view, repo, T
        divs = sorted((d, a) for d, a in divs if d > view.t0 and a > 0)
        tau = lambda d: view.clock.tau(d, view.t0)
        self._tau = tau
        self._ex = np.array([(d - view.t0).days for d, _ in divs], float)
        self._amount, self._div_tau = np.array([a for _, a in divs], float), np.array([tau(d) for d, _ in divs], float)
        self._div_z = np.array([view.z(d) for d, _ in divs], float) * self._div_tau

    def solve(self, pairs: list[PairQuotes]) -> tuple[float, dict[date, ExpiryForward]]:
        """(starting level, forward per expiry). Each pass measures every forward under the one before."""
        self.at = [_Expiry(self, p) for p in pairs]
        at, level = self.at, None
        for passes in range(1, config.AMERICAN_FORWARD_PASSES + 1):
            F = np.array([e.measured for e in at])
            level = self._level(F, np.array([e.error for e in at]))
            moved = [e.measure(level) for e in at]
            if max(moved) < config.AMERICAN_FORWARD_TOL:
                break
        else:
            logger.warning("forwards still moving by %.1e after %d passes", max(moved), passes)
        logger.debug("forwards settled in %d passes", passes)
        return level, {e.pairs.expiry: e.result(level) for e in at}

    def _level(self, F: np.ndarray, error: np.ndarray) -> float:
        G = np.array([e.growth(self.repo) for e in self.at])
        paid = np.array([e.paid(self.repo).sum() for e in self.at])
        w = (G / error) ** 2
        return float(np.sum(w * (F / G + paid)) / np.sum(w))


class _Expiry:
    """One expiry while its forward is being solved."""

    def __init__(self, s: ForwardSolver, pairs: PairQuotes):
        self.s, self.pairs = s, pairs
        e, view = pairs.expiry, s.view
        self.tau, self.z = s._tau(e), view.z(e)
        self.discount = view.discount(e)
        self.life = max((e - view.t0).days / 365.0, s.T[e])
        self.live = s._ex <= (e - view.t0).days
        i = int(np.argmin(np.abs(pairs.call - pairs.put)))
        self.measured = float(pairs.strike[i] + pairs.call[i] - pairs.put[i])       # near enough to choose strikes with
        self.error = float(pairs.half_width.min() / self.discount)
        self._last: tuple[float, float] | None = None                              # (measured under, how far it then moved)

    def growth(self, repo: float) -> float:
        return float(np.exp((self.z + repo) * self.tau))

    def paid(self, repo: float) -> np.ndarray:
        """Today's value of each dividend up to this expiry, growing at the curve plus repo."""
        s = self.s
        return (s._amount * np.exp(-s._div_z - repo * s._div_tau))[self.live]

    def repo_for(self, forward: float, level: float) -> float:
        """The repo at which the marked dividends give this forward (Newton)."""
        repo, tau_d = self.s.repo, self.s._div_tau[self.live]
        for _ in range(20):
            G, pv = self.growth(repo), self.paid(repo)
            miss = G * (level - pv.sum()) - forward
            repo -= miss / (self.tau * G * (level - pv.sum()) + G * (pv * tau_d).sum())
            if abs(miss) < 1e-10 * forward:
                break
        return float(repo)

    def tree(self, forward: float, level: float) -> tuple[ExpiryTree, float]:
        s = self.s
        if self.tau <= 0:                                    # expires today: nothing accrues, the stock is the forward
            return ExpiryTree(forward, self.life, 0.0, 0.0, (), ()), s.repo
        repo, k = self.repo_for(forward, level), self.tau / self.life
        return ExpiryTree(level, self.life, -np.log(self.discount) / self.life, (self.z + repo) * k,
                          s._ex[self.live] / 365.0, self.paid(repo)), repo

    def measure(self, level: float) -> float:
        """Measure the forward with early exercise as it is under the current one; returns the move, as a fraction."""
        x = self.measured
        vols = AmericanVols(self.tree(x, level)[0])
        p = self.pairs
        near = p.take(np.sort(np.argsort(np.abs(np.log(p.strike / x)), kind="stable")[:config.AMERICAN_PAIRS]))
        out_call = near.strike >= x
        sigma = vols.european_vol(np.where(out_call, near.call, near.put), near.strike, out_call)
        ok = np.isfinite(sigma) & (sigma > 0)
        sigma = np.where(ok, sigma, np.median(sigma[ok]) if ok.any() else 0.3)
        n = len(near.strike)
        early = vols.tree.early_exercise(np.tile(near.strike, 2), np.tile(sigma, 2), np.repeat([True, False], n))
        f = near.strike + ((near.call - early[:n]) - (near.put - early[n:])) / self.discount
        h = near.half_width / self.discount
        order = np.argsort(f)
        weight = (1.0 / h)[order].cumsum()
        got = float(f[order][np.searchsorted(weight, weight[-1] / 2)])
        room = (f + h).min() - (f - h).max()
        self.error = float(max(room / 2 if room > 0 else h.min(), config.AMERICAN_MIN_ERROR * got))
        move = got - x
        last, self._last = self._last, (x, move)
        ahead = got
        if last is not None and move != last[1]:             # where the last two moves, on a line, reach zero
            ahead = x - move * (x - last[0]) / (move - last[1])
            if not abs(ahead - got) < 5 * abs(move):
                ahead = got
        self.measured = ahead
        return abs(move) / got

    def result(self, level: float) -> ExpiryForward:
        tree, repo = self.tree(self.measured, level)
        return ExpiryForward(self.pairs.expiry, self.measured, self.discount, self.error, repo, tree)
