"""NDX paths on the fund's grid: the monthly chain (coupling run A) split into pieces at the grid dates.

Month k = (T_{k-1}, T_k] has state h_k (h_1 = 0, h_{k+1} = lam h_k + Z_k) and law Z_k = mu_k + sigma_k eps with
eps ~ standardised NIG(s0, kappa0): sigma_1 is that shape's scale fitted to the first monthly, sigma_k(h) for k >= 2 the
fitted step law, mu_k the martingale drift. NIG is infinitely divisible, so a piece covering a fraction w of the
month's business time is
    Z = w mu_k + sqrt(w) sigma_k eps_w,   eps_w ~ standardised NIG(s0 / sqrt(w), kappa0 / w),
independent pieces that add up to Z_k in law, each a martingale increment (E e^Z = 1). The monthly laws are the
calibrated ones; between monthlies, variance accrues linearly in business time.

State at a grid node: (h, g). h sets the law of the rest of the current month; g = lam h + (Z of the month so far)
is next month's state before the rest of this month is added. A node on a month end holds the new month's (h, g).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vol_fitter.coupling import chain, nig
from vol_fitter.coupling.models import CouplingError, NigShape, StepFit


@dataclass(frozen=True)
class Piece:
    month: int                       # 1-based month k
    w: float                         # fraction of month k's business time
    node: int | None                 # grid node at its end, if any
    month_end: bool


def schedule(month_sessions: list[int], node_sessions: list[int]) -> list[Piece]:
    """Pieces from today to the last node, cut at every node and month end (times in trading sessions)."""
    if any(b <= a for a, b in zip(node_sessions, node_sessions[1:])):
        raise CouplingError("grid nodes must fall on distinct, increasing sessions")
    last = node_sessions[-1]
    if last > month_sessions[-1]:
        raise CouplingError("the grid runs past the last monthly")
    times = sorted(set(node_sessions) | {m for m in month_sessions if m <= last})
    pieces, prev = [], 0
    for t in times:
        k = next(i for i, m in enumerate(month_sessions, start=1) if m >= t)
        start = month_sessions[k - 2] if k > 1 else 0
        pieces.append(Piece(month=k, w=(t - prev) / (month_sessions[k - 1] - start),
                            node=node_sessions.index(t) if t in node_sessions else None,
                            month_end=t == month_sessions[k - 1]))
        prev = t
    return pieces


class MonthLaws:
    """sigma_k(h) and mu_k for each month: steps from the calibrated chain (step k at index k - 1)."""

    def __init__(self, steps: tuple[StepFit, ...], shape: NigShape, sigma1: float, lam: float):
        self.steps, self.shape, self.sigma1, self.lam = steps, shape, sigma1, lam

    def sigma(self, k: int, h: np.ndarray) -> np.ndarray:
        if k == 1:
            return np.full(np.shape(h), self.sigma1)
        st = self.steps[k - 1]
        return chain.sigma_k(np.clip(h, st.h_lo, st.h_hi), st.v0, st.c, st.h_mean, st.h_norm, st.k)

    def piece(self, k: int, w: float, h: np.ndarray, eps_w: np.ndarray) -> np.ndarray:
        sig = self.sigma(k, h)
        mu = chain.mu_k(sig, self.shape.s, self.shape.kappa, step=k)
        return w * mu + np.sqrt(w) * sig * eps_w

    def piece_shape(self, w: float) -> NigShape:
        return nig.shape_from_moments(self.shape.s / np.sqrt(w), self.shape.kappa / w)


@dataclass(frozen=True)
class GridPaths:
    Y: np.ndarray                    # (paths, nodes): ln(S / F) at each node
    h: np.ndarray                    # (paths, nodes)
    g: np.ndarray                    # (paths, nodes)


def simulate(pieces: list[Piece], laws: MonthLaws, n_nodes: int, n_paths: int, seed: int) -> GridPaths:
    rng = np.random.default_rng(seed)
    Y, H, G = (np.full((n_paths, n_nodes), np.nan) for _ in range(3))
    y, h, g = np.zeros(n_paths), np.zeros(n_paths), np.zeros(n_paths)
    for p in pieces:
        z = laws.piece(p.month, p.w, h, nig.sample(laws.piece_shape(p.w), rng, n_paths))
        y, g = y + z, g + z
        if p.month_end:
            h = g
            g = laws.lam * h
        if p.node is not None:
            Y[:, p.node], H[:, p.node], G[:, p.node] = y, h, g
    return GridPaths(Y, H, G)


@dataclass(frozen=True)
class CallTable:
    h: np.ndarray                    # state grids (length 1 where the state is the same on every path)
    g: np.ndarray
    ln_m: np.ndarray                 # ln(K / forward), even spacing
    price: np.ndarray                # (len h, len g, len ln_m): E[(e^R - m)^+ | h, g] per unit forward

    def __call__(self, h, g, ln_m) -> np.ndarray:
        """Trilinear; states clamped to their grids; ln m past the grid: 1 - m below, 0 above."""
        def axis(grid, x):
            if len(grid) == 1:
                return np.zeros(np.shape(x), dtype=np.int64), np.zeros(np.shape(x)), 0
            x = np.clip(x, grid[0], grid[-1])
            i = np.clip(np.searchsorted(grid, x) - 1, 0, len(grid) - 2)
            return i, (x - grid[i]) / (grid[i + 1] - grid[i]), 1
        ih, wh, dh = axis(self.h, np.asarray(h, dtype=float))
        ig, wg, dg = axis(self.g, np.asarray(g, dtype=float))
        ln_m = np.asarray(ln_m, dtype=float)
        dm = self.ln_m[1] - self.ln_m[0]
        pos = np.clip((ln_m - self.ln_m[0]) / dm, 0.0, len(self.ln_m) - 1.0)
        im = np.clip(np.floor(pos).astype(np.int64), 0, len(self.ln_m) - 2)
        wm = pos - im
        p = self.price
        out = np.zeros(np.shape(ln_m))
        for a, wa in ((0, 1 - wh), (dh, wh)):
            for b, wb in ((0, 1 - wg), (dg, wg)):
                for c, wc in ((0, 1 - wm), (1, wm)):
                    out = out + wa * wb * wc * p[ih + a, ig + b, im + c]
        out = np.where(ln_m < self.ln_m[0], 1.0 - np.exp(ln_m), out)
        return np.where(ln_m > self.ln_m[-1], 0.0, out)


class ForwardSim:
    """Inner paths from a grid of states at one node to a later node; one pool of draws per piece, shared by every
    table (common random numbers). Each state's e^R is divided by its mean: a control variate for E e^R = 1."""

    def __init__(self, pieces: list[Piece], laws: MonthLaws, n_inner: int = 10_000, seed: int = 7, n_h: int = 21,
                 n_g: int = 25, ln_m_max: float = 0.8, n_m: int = 321):
        rng = np.random.default_rng(seed)
        self.pieces, self.laws = pieces, laws
        self.pool = [nig.sample(laws.piece_shape(p.w), rng, n_inner) for p in pieces]
        self.at = {p.node: i for i, p in enumerate(pieces) if p.node is not None}
        self.n_h, self.n_g = n_h, n_g
        self.ln_m = np.linspace(-ln_m_max, ln_m_max, n_m)

    @staticmethod
    def _grid(x: np.ndarray, n: int) -> np.ndarray:
        lo, hi = np.quantile(x, [0.0005, 0.9995])
        return np.array([float(np.mean(x))]) if hi - lo < 1e-12 else np.linspace(lo, hi, n)

    def returns(self, j: int, j2: int, h: np.ndarray, g: np.ndarray) -> np.ndarray:
        """R = Y_{j2} - Y_j on the inner paths: (len h, len g, inner paths)."""
        n = len(self.pool[0])
        hh = np.broadcast_to(h[:, None, None], (len(h), len(g), n)).copy()
        gg = np.broadcast_to(g[None, :, None], (len(h), len(g), n)).copy()
        R = np.zeros_like(hh)
        for i in range(self.at[j] + 1, self.at[j2] + 1):
            p = self.pieces[i]
            z = self.laws.piece(p.month, p.w, hh, self.pool[i])
            R += z
            gg += z
            if p.month_end:
                hh = gg
                gg = self.laws.lam * hh
        return R

    def table(self, j: int, j2: int, h_outer: np.ndarray, g_outer: np.ndarray) -> CallTable:
        h, g = self._grid(h_outer, self.n_h), self._grid(g_outer, self.n_g)
        e = np.exp(self.returns(j, j2, h, g)).reshape(len(h) * len(g), -1)
        e /= e.mean(axis=1, keepdims=True)
        m = np.exp(self.ln_m)
        n = e.shape[1]
        price = np.empty((e.shape[0], len(m)))
        for r in range(e.shape[0]):
            s = np.sort(e[r])
            above = np.concatenate([np.cumsum(s[::-1])[::-1], [0.0]])
            i = np.searchsorted(s, m, side="right")
            price[r] = (above[i] - m * (n - i)) / n
        return CallTable(h=h, g=g, ln_m=self.ln_m, price=price.reshape(len(h), len(g), len(m)))
