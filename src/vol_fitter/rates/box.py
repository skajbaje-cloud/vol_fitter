"""The discounting spread over the rate curve that European call/put pairs imply, expiry by expiry.

At one expiry C - P = DF (F - K) at every strike, so the slope across strikes is the discount factor
(the same thing a box spread trades) and

    d = -ln(DF) / tau - z

American options need their early-exercise value removed first; that is done in carry_rlhf.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Sequence

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing.robust_regression import lad_line_fit
from vol_fitter.rates.curve_view import CurveView

logger = get_logger(__name__)


@dataclass(frozen=True)
class BoxPoint:
    expiry: date
    tau: float
    n_strikes: int
    discount_factor: float
    forward: float
    spread: float                  # over the curve, continuously compounded


def pairs(quotes: pd.DataFrame) -> pd.DataFrame:
    """Strikes with a two-sided quote on both the call and the put: expiry_date, strike, y = C - P, half_width."""
    q = quotes[(quotes["bid"] > 0) & (quotes["ask"] > quotes["bid"])]
    q = q.assign(mid=(q["bid"] + q["ask"]) / 2, width=q["ask"] - q["bid"])
    keep = ["expiry_date", "strike", "mid", "width"]
    p = q.loc[q["is_call"] == 1, keep].merge(q.loc[q["is_call"] == 0, keep], on=["expiry_date", "strike"], suffixes=("_c", "_p"))
    return p.assign(y=p["mid_c"] - p["mid_p"], half_width=(p["width_c"] + p["width_p"]) / 2)


class BoxSpread:
    def __init__(self, max_log_moneyness: float = config.BOX_MAX_LOG_MONEYNESS, min_strikes: int = config.BOX_MIN_STRIKES,
                 min_tau: float = config.BOX_MIN_TAU):
        self.max_log_moneyness = max_log_moneyness
        self.min_strikes = min_strikes
        self.min_tau = min_tau

    def by_expiry(self, quotes: pd.DataFrame, spot: float, view: CurveView) -> list[BoxPoint]:
        p = pairs(quotes)
        p = p[np.log(p["strike"] / spot).abs() < self.max_log_moneyness]
        out = []
        for expiry, g in p.groupby("expiry_date"):
            tau = view.clock.tau(expiry, view.t0)
            if len(g) < self.min_strikes or tau < self.min_tau:
                continue
            # strikes measured from spot: with raw strikes of 25,000 the line's level and slope are nearly collinear
            level, slope, _ = lad_line_fit(g["strike"] / spot - 1.0, g["y"] / spot, 1.0 / g["half_width"])
            if slope >= 0:
                logger.warning("box spread at %s skipped: calls minus puts rises with strike", expiry)
                continue
            out.append(BoxPoint(expiry, tau, len(g), -slope, spot * (1.0 - level / slope), -np.log(-slope) / tau - view.z(expiry)))
        return out


def suggestion(points: Sequence[BoxPoint], min_tau: float = config.BOX_SUGGEST_MIN_TAU) -> float | None:
    """The middle of the longer expiries, where a price error moves the rate least. Shown, never applied."""
    far = [p.spread for p in points if p.tau >= min_tau]
    return float(np.median(far)) if far else None
