"""Which source(s) a snapshot uses, in what order, and when to give up on one.

Modes: "lseg", "ibkr", or "ibkr_then_lseg" (IBKR first; the whole snapshot is
re-taken from LSEG when IBKR is unreachable, errors, or fails the quality check;
sources are never mixed inside one snapshot). After IBKR fails to connect it is
skipped for config.IB_DOWN_RETRY_MIN, so a batch of names doesn't wait on each.
"""
from __future__ import annotations

import time

from vol_fitter import config
from vol_fitter.logging_setup import get_logger
from vol_fitter.snapshot.models import SnapResult
from vol_fitter.snapshot.sources.base import MarketDataSource

logger = get_logger(__name__)

_ORDER = {"lseg": ("lseg",), "ibkr": ("ibkr",), "ibkr_then_lseg": ("ibkr", "lseg")}
_down_until: dict[str, float] = {}


def source_order(mode: str | None) -> tuple[str, ...]:
    mode = mode or config.DATA_SOURCE
    if mode not in _ORDER:
        raise ValueError(f"unknown data source '{mode}' (expected one of {', '.join(_ORDER)})")
    return _ORDER[mode]


def open_source(kind: str) -> MarketDataSource:
    """A not-yet-opened source; use it as a context manager."""
    if kind == "lseg":
        from vol_fitter.snapshot.sources.lseg import LsegSource
        return LsegSource()
    if kind == "ibkr":
        from vol_fitter.snapshot.sources.ibkr import IbkrSource
        return IbkrSource()
    raise ValueError(f"unknown source '{kind}'")


def mark_down(kind: str, minutes: float = config.IB_DOWN_RETRY_MIN) -> None:
    _down_until[kind] = time.monotonic() + 60 * minutes
    logger.warning("%s marked unreachable for %.0f min", kind, minutes)


def is_down(kind: str) -> bool:
    return time.monotonic() < _down_until.get(kind, 0.0)


def clear_down(kind: str) -> None:
    _down_until.pop(kind, None)


def quality_problem(result: SnapResult, min_two_sided: float = config.QUALITY_MIN_TWO_SIDED) -> str | None:
    """Why a snapshot isn't good enough to keep when another source could be tried, or None."""
    share = result.meta.two_sided_share or 0.0
    if share < min_two_sided:
        return f"only {share:.0%} of the window quoted on both sides (need {min_two_sided:.0%})"
    if result.batches and result.batches[0].spot is None:
        return "no spot in the carry snap"
    return None
