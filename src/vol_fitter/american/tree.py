"""Early-exercise value on a Leisen-Reimer binomial tree with discrete dividends, for the options of one expiry.

S* = L - sum PV(dividends in (0, T]) grows at b and is discounted at r. A node's stock price is S* there plus the value
of the dividends still to come, and that price is what exercise is tested on. Ex-dates snap to the nearest step.

Only American minus European is taken from the tree, both on the same nodes, so its error mostly cancels; the European
price itself is Black-76 (american/vols.py). Same maths as carry_rlhf's pricing/tree_numpy.py; tests/test_american.py
holds the two together.
"""
from __future__ import annotations

import numpy as np
from scipy.special import gammaln

from vol_fitter import config


def _log_h(z: np.ndarray, n: int) -> np.ndarray:
    """log of the Peizer-Pratt (method 2) inversion; accurate when it is near 0 or 1."""
    a = z / (n + 1.0 / 3.0 + 0.1 / (n + 1.0))
    x = a * a * (n + 1.0 / 6.0)
    log_small = np.log(0.5) - x - np.log1p(np.sqrt(-np.expm1(-x)))
    return np.where(z < 0, log_small, np.log1p(-np.exp(log_small)))


class ExpiryTree:
    def __init__(self, level: float, T: float, r: float, b: float, div_t, div_pv, n: int = config.AMERICAN_TREE_STEPS):
        """T in calendar years; r and b are zero rates to T; div_pv is each dividend over its growth to its ex-date."""
        if n < 3 or n % 2 == 0:
            raise ValueError(f"Leisen-Reimer needs an odd step count of 3 or more, got {n}")
        t, pv = np.asarray(div_t, float), np.asarray(div_pv, float)
        live = (t > 0) & (t <= T)
        t, pv = t[live], pv[live]
        self.T, self.r, self.b, self.n = float(T), float(r), float(b), n
        self.s_star = float(level - pv.sum())
        self.forward, self.discount = self.s_star * np.exp(b * T), np.exp(-r * T)
        dt, steps = T / n, np.arange(n + 1)
        ex = np.clip(np.rint(t / dt), 1, n)
        self._to_come = ((steps[:, None] < ex[None, :]) * pv).sum(axis=1) * np.exp(b * dt * steps)
        self._log_choose = (gammaln(n + 1) - gammaln(steps + 1) - gammaln(n - steps + 1))[:, None]

    def early_exercise(self, K, sigma, is_call) -> np.ndarray:
        """American minus European value per option; sigma is on calendar time."""
        n, dt = self.n, self.T / self.n
        K, sigma, side = np.asarray(K, float), np.asarray(sigma, float), np.where(is_call, 1.0, -1.0)
        sd = sigma * np.sqrt(self.T)
        d1 = np.log(self.forward / K) / sd + 0.5 * sd
        d2 = d1 - sd
        log_p, log_q, grow = _log_h(d2, n), _log_h(-d2, n), self.b * dt
        log_u, log_d = grow + _log_h(d1, n) - log_p, grow + _log_h(-d1, n) - log_q
        j, disc, p, q = np.arange(n + 1)[:, None], np.exp(-self.r * dt), np.exp(log_p), np.exp(log_q)

        stock = self.s_star * np.exp(n * log_d + j * (log_u - log_d))
        value = np.maximum(side * (stock - K), 0.0)
        european = self.discount * (np.exp(self._log_choose + j * log_p + (n - j) * log_q) * value).sum(axis=0)
        up, down, inv_d, spare = p * disc, q * disc, np.exp(-log_d), np.empty_like(value)
        for k in range(n - 1, -1, -1):
            s, v, t = stock[:k + 1], value[:k + 1], spare[:k + 1]
            s *= inv_d
            np.multiply(value[1:k + 2], up, out=t)              # the up child, before v is overwritten
            v *= down
            v += t
            np.add(s, self._to_come[k], out=t)
            t -= K
            t *= side
            np.maximum(v, t, out=v)
        return np.maximum(value[0] - european, 0.0)
