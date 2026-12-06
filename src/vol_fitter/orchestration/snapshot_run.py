"""Snap one underlying, price it, persist it -- shared by the CLI and the web job queue."""
from __future__ import annotations

import time
from dataclasses import asdict, replace

import pandas as pd

from vol_fitter import config
from vol_fitter.db import schema
from vol_fitter.db.models import NameRecord, SnapshotRecord
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.models import SnapshotRunResult
from vol_fitter.pricing.black76_pricer import Black76Pricer
from vol_fitter.pricing.carry_forward import fit_carry_forwards
from vol_fitter.pricing.forward_fitter import ForwardFitter
from vol_fitter.snapshot.ib_mapping import resolve_ib_contract
from vol_fitter.snapshot.models import SnapResult
from vol_fitter.snapshot.snapshot_service import SnapshotService
from vol_fitter.snapshot.sources import select
from vol_fitter.snapshot.sources.base import NameSpec, SourceUnavailableError
from vol_fitter.snapshot.universe_cache import UniverseCache

logger = get_logger(__name__)

_RAW_QUOTE_COLS = [c.name for c in schema.raw_quotes.columns if c.name != "id"]
_CARRY_QUOTE_COLS = [c.name for c in schema.carry_quotes.columns if c.name != "id"]
_CARRY_MATURITY_COLS = [c.name for c in schema.carry_maturities.columns if c.name != "id"]
_BATCH_COLS = [c.name for c in schema.snapshot_batches.columns if c.name != "id"]
_MATURITY_COLS = [
    "name_id", "snapshot_ts", "expiry_date", "T", "forward", "discount_factor",
    "n_strikes_forward", "n_strikes_df", "forward_fit_resid", "df_fit_resid", "batch_spot",
]


class UnregisteredNameError(ValueError):
    pass


def snap_with_fallback(spec: NameSpec, mode: str | None, expiry_filter: str = "all",
                       opener=None) -> SnapResult:
    """Take the snapshot from the first source in the mode's order that delivers a good one.

    Every source but the last is passed over when it is unreachable, raises, or fails the
    quality check; the reasons end up in meta.fallback_reason. The last source's errors raise.
    """
    order = select.source_order(mode)
    opener = opener or select.open_source
    reasons: list[str] = []
    for i, kind in enumerate(order):
        last = i == len(order) - 1
        if kind == "ibkr" and spec.ib_contract is None:
            if last:
                raise ValueError(f"{spec.name}: no IBKR contract mapping; set one on the name or use LSEG")
            reasons.append("ibkr: no contract mapping")
            continue
        if select.is_down(kind) and not last:
            reasons.append(f"{kind}: unreachable at the last try")
            continue
        try:
            with opener(kind) as source:
                result = SnapshotService(source, UniverseCache(source, spec), spec, expiry_filter=expiry_filter,
                                         timezone=spec.timezone).snap()
            select.clear_down(kind)
        except SourceUnavailableError as exc:
            select.mark_down(kind)
            if last:
                raise
            reasons.append(f"{kind}: {exc}")
            logger.warning("%s: %s unavailable, trying %s: %s", spec.name, kind, order[i + 1], exc)
            continue
        except Exception as exc:
            if last:
                raise
            reasons.append(f"{kind}: {exc}")
            logger.warning("%s: %s snapshot failed, trying %s: %s", spec.name, kind, order[i + 1], exc)
            continue
        problem = None if last else select.quality_problem(result)
        if problem:
            reasons.append(f"{kind}: {problem}")
            logger.warning("%s: %s snapshot rejected, trying %s: %s", spec.name, kind, order[i + 1], problem)
            continue
        return replace(result, meta=replace(result.meta, fallback_reason="; ".join(reasons)[:255] or None))
    raise AssertionError("unreachable: the last source either returns or raises")


def _batch_spots(result: SnapResult) -> dict:
    """expiry -> spot of the batch holding its nearest-the-money strikes (the first batch it appears in)."""
    spot_of = {b.batch_no: (b.spot if b.spot is not None else result.meta.spot) for b in result.batches}
    first = result.quotes.groupby("expiry_date")["batch_no"].min()
    return {e: spot_of.get(no, result.meta.spot) for e, no in first.items()}


def run_snapshot(repo: VolFitterRepository, underlying: str, chain_ric: str | None = None,
                 source: str | None = None) -> SnapshotRunResult:
    """Snap `underlying`, fit forwards/DF, price every quote, persist all of it.

    chain_ric is only needed the first time a name is used; afterwards it's
    looked up from the `names` table. source overrides the name's data source
    (names.data_source, else config.DATA_SOURCE) for this run.
    """
    t0 = time.time()
    existing = repo.get_name(underlying)
    chain_ric = chain_ric or (existing.chain_ric if existing else None)
    if not chain_ric:
        raise UnregisteredNameError(f"'{underlying}' isn't registered yet -- supply a chain_ric once to register it.")

    # An existing name's settings are left alone; a run only registers a name that's missing.
    name_id = existing.name_id if existing else repo.get_or_create_name_id(NameRecord(name=underlying, chain_ric=chain_ric))
    expiry_filter = existing.expiry_filter if existing else "all"
    spec = NameSpec(name=underlying, chain_ric=chain_ric, timezone=existing.timezone if existing else None,
                    ib_contract=resolve_ib_contract(underlying, existing.ib_contract if existing else None))
    mode = source or (existing.data_source if existing else None) or config.DATA_SOURCE
    result = snap_with_fallback(spec, mode, expiry_filter)
    quotes, meta = result.quotes, result.meta

    forwards = ForwardFitter().fit_all(quotes)
    priced = Black76Pricer().price_quotes(quotes, forwards)
    priced["name_id"] = name_id
    priced["snapshot_ts"] = meta.snapshot_ts

    forwards_df = pd.DataFrame([f.__dict__ for f in forwards])
    forwards_df["name_id"] = name_id
    forwards_df["snapshot_ts"] = meta.snapshot_ts
    if len(forwards_df):
        forwards_df["batch_spot"] = forwards_df["expiry_date"].map(_batch_spots(result))

    carry_fwd = fit_carry_forwards(result.carry, {f.expiry_date: f.discount_factor for f in forwards})
    for df in (carry_fwd, result.carry):
        df["name_id"], df["snapshot_ts"] = name_id, meta.snapshot_ts
    carry_fwd["spot"] = meta.spot
    batches = pd.DataFrame([asdict(b) for b in result.batches])
    batches["name_id"], batches["snapshot_ts"] = name_id, meta.snapshot_ts

    repo.upsert_snapshot(SnapshotRecord(
        name_id=name_id, snapshot_ts=meta.snapshot_ts, spot=meta.spot,
        universe_size=meta.universe_size, window_size=meta.window_size,
        snap_duration_sec=meta.snap_duration_sec, status=meta.status, source=meta.source,
        quote_delay_sec=meta.quote_delay_sec, two_sided_share=meta.two_sided_share,
        fallback_reason=meta.fallback_reason,
    ))
    n_quotes = repo.insert_quotes(priced.reindex(columns=_RAW_QUOTE_COLS))
    n_maturities = repo.upsert_maturity_params(forwards_df.reindex(columns=_MATURITY_COLS))
    repo.upsert_snapshot_batches(batches.reindex(columns=_BATCH_COLS))
    n_carry = repo.insert_carry_quotes(result.carry.reindex(columns=_CARRY_QUOTE_COLS))
    repo.upsert_carry_maturities(carry_fwd.reindex(columns=_CARRY_MATURITY_COLS))
    logger.info("persisted %d quotes, %d maturity rows, %d carry quotes (%d carry forwards) for %s @ %s via %s%s",
                n_quotes, n_maturities, n_carry, len(carry_fwd), underlying, meta.snapshot_ts, meta.source,
                f" (fallback: {meta.fallback_reason})" if meta.fallback_reason else "")

    return SnapshotRunResult(
        name=underlying, snapshot_ts=meta.snapshot_ts, spot=meta.spot, window_vol=meta.window_vol,
        universe_size=meta.universe_size, window_size=meta.window_size,
        n_quotes=n_quotes, n_maturities=n_maturities, duration_sec=time.time() - t0,
        source=meta.source, quote_delay_sec=meta.quote_delay_sec, fallback_reason=meta.fallback_reason,
        n_batches=len(result.batches), n_carry_quotes=n_carry, n_carry_expiries=len(carry_fwd),
    )
