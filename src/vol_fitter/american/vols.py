"""American prices and implied vols of one expiry: Black-76 plus the tree's early-exercise value.

    price(sigma) = Black-76(F, K, sigma) + early exercise(K, sigma)

An option with no early-exercise value therefore gets exactly its Black-76 vol.
"""
from __future__ import annotations

import numpy as np

from vol_fitter import config
from vol_fitter.american.tree import ExpiryTree
from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing import black76_formulas
from vol_fitter.pricing.black76_pricer import Black76Pricer

logger = get_logger(__name__)


class AmericanVols:
    def __init__(self, tree: ExpiryTree):
        self.tree = tree

    def european(self, K, sigma, is_call) -> np.ndarray:
        return black76_formulas.price(self.tree.forward, K, self.tree.T, sigma, self.tree.discount, is_call)

    def price(self, K, sigma, is_call) -> np.ndarray:
        return self.european(K, sigma, is_call) + self.tree.early_exercise(K, sigma, is_call)

    def european_vol(self, price, K, is_call) -> np.ndarray:
        """The Black-76 vol of a price that has no early exercise in it; NaN if there is none."""
        full = lambda x: np.full(len(K), x)
        with np.errstate(invalid="ignore", divide="ignore"):
            return Black76Pricer.implied_vol(price, full(self.tree.forward), K, full(self.tree.T), full(self.tree.discount), is_call)

    def implied(self, price, K, is_call) -> np.ndarray:
        """Vol per quote on calendar time; NaN where no vol between the limits gives its price (such as a bid below
        what exercising now pays). Secant steps kept inside a bracket."""
        price, K, is_call = np.asarray(price, float), np.asarray(K, float), np.asarray(is_call, bool)
        out = np.full(len(K), np.nan)
        floor = self.price(K, np.full(len(K), config.AMERICAN_VOL_MIN), is_call)
        with np.errstate(invalid="ignore"):
            i = np.flatnonzero(price > floor)
        if not len(i):
            return out
        P, K, is_call, tol = price[i], K[i], is_call[i], config.AMERICAN_PRICE_TOL * self.tree.s_star
        lo, hi = np.full(len(i), config.AMERICAN_VOL_MIN), np.full(len(i), config.AMERICAN_VOL_MAX)
        x = self._start(P, K, is_call)
        f = self.price(K, x, is_call) - P
        slope = self._vega(K, x)
        live = np.arange(len(i))
        for _ in range(config.AMERICAN_VOL_STEPS):
            hi[live] = np.where(f[live] > 0, x[live], hi[live])
            lo[live] = np.where(f[live] > 0, lo[live], x[live])
            live = live[(np.abs(f[live]) > tol) & (hi[live] - lo[live] > 1e-9)]
            if not len(live):
                break
            with np.errstate(invalid="ignore", divide="ignore"):
                step = x[live] - f[live] / slope[live]
            inside = (step > lo[live]) & (step < hi[live])
            new = np.where(inside, step, 0.5 * (lo[live] + hi[live]))
            g = self.price(K[live], new, is_call[live]) - P[live]
            with np.errstate(invalid="ignore", divide="ignore"):
                slope[live] = (g - f[live]) / (new - x[live])
            x[live], f[live] = new, g
        else:
            logger.warning("%d of %d American vols didn't settle", len(live), len(i))
        out[i] = np.where(x < 0.999 * config.AMERICAN_VOL_MAX, x, np.nan)
        return out

    def _start(self, P, K, is_call) -> np.ndarray:
        """The price's own Black-76 vol. Without one (below European intrinsic), the nearest strike's that has one."""
        x = self.european_vol(P, K, is_call)
        ok = np.isfinite(x) & (x > config.AMERICAN_VOL_MIN) & (x < config.AMERICAN_VOL_MAX)
        if not ok.any():
            return np.full(len(K), 0.3)
        order = np.argsort(K[ok], kind="stable")
        return np.where(ok, x, np.interp(K, K[ok][order], x[ok][order]))

    def _vega(self, K, sigma) -> np.ndarray:
        t = self.tree
        d1 = np.log(t.forward / K) / (sigma * np.sqrt(t.T)) + 0.5 * sigma * np.sqrt(t.T)
        return t.discount * t.forward * np.sqrt(t.T) * np.exp(-0.5 * d1 * d1) / np.sqrt(2 * np.pi)
