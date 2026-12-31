"""Fit the delta smiles of one stored snapshot and persist them.

method="joint" (default): every expiry in one objective -- bid-ask walls per expiry, a term
pull between adjacent expiries, and a band around yesterday's group median (vol_fitter.joint_fit)
-- started from that median. No previous-fit anchor.

method="independent": each expiry fitted on its own with bidask_fit. The latest earlier
successful fit of the same expiry (within ANCHOR_MAX_AGE_DAYS) is the warm start, and --
when config.ANCHOR_LAMBDA > 0 -- also the parameter-space anchor.

The forward is the name's forward_source: implied (stored with the snapshot) or div_repo (built from the snapshot's
spot and the div repo in force that day, quotes repriced on it). A name with American options that doesn't force the
European pricer is fitted on vol_fitter.american instead. The fit rows record which, and the forward itself.
"""
from __future__ import annotations

import time
from datetime import datetime

import numpy as np
import pandas as pd

from vol_fitter import config
from vol_fitter.bidask_fit import BidAskFitter, FitConfig, FitResult, QuoteClass
from vol_fitter.db.fit_queries import UNSOLVED
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.american.models import AmericanError
from vol_fitter.div_repo.source import check_source, fit_source, on_forward
from vol_fitter.joint_fit import GroupReference, JointFitter, expiries_by_T, start_params
from vol_fitter.logging_setup import get_logger
from vol_fitter.orchestration.models import ExpiryFitSummary, FitRunResult
from vol_fitter.orchestration.snapshot_run import UnregisteredNameError
from vol_fitter.smile import DeltaSmileModel, FitFrameBuilder, SmileParams

logger = get_logger(__name__)

METHODS = ("joint", "independent")


def default_fit_config(lam_a: float = config.ANCHOR_LAMBDA) -> FitConfig:
    return FitConfig(lam_a=lam_a, anchor_scale=config.ANCHOR_SCALE, taper_col="otm_delta")


def run_fit(
    repo: VolFitterRepository,
    underlying: str,
    snapshot_ts: datetime | None = None,
    anchor: bool = True,
    cfg: FitConfig | None = None,
    model: DeltaSmileModel | None = None,
    method: str = config.FIT_METHOD,
    forward_source: str | None = None,
) -> FitRunResult:
    """anchor only applies to method="independent". forward_source None = the name's own setting."""
    if method not in METHODS:
        raise ValueError(f"unknown fit method '{method}'")
    t0 = time.time()
    rec = repo.get_name(underlying)
    if rec is None:
        raise UnregisteredNameError(f"'{underlying}' isn't registered")
    if snapshot_ts is None:
        stamps = repo.list_snapshot_timestamps(rec.name_id)
        if not stamps:
            raise ValueError(f"no snapshots stored for {underlying}")
        snapshot_ts = stamps[0]
    cfg = cfg or default_fit_config()
    model = model or DeltaSmileModel()
    fitter = BidAskFitter(cfg)

    source = check_source(forward_source) if forward_source else fit_source(rec)
    quotes, mats, _ = on_forward(repo, rec, snapshot_ts, repo.fetch_quotes(rec.name_id, snapshot_ts),
                                 repo.fetch_maturity_params(rec.name_id, snapshot_ts), source)
    frame = FitFrameBuilder().build(quotes, mats)
    if frame.empty:
        fits = []
    elif method == "joint":
        fits = fit_joint(frame, model, fitter, group_reference(repo, rec.group_name, snapshot_ts))
    else:
        fits = fit_independent(frame, model, fitter, _previous_fits(repo, rec.name_id, snapshot_ts) if anchor else {})

    fit_ts = datetime.now().replace(microsecond=0)
    made_on = {r.expiry_date: (r.forward, r.discount_factor) for r in mats.itertuples()} if source != "implied" else {}
    mat_rows, quote_frames, summaries = [], [], []
    for expiry, grp, res, anchor_ts in fits:
        summary = _summary(expiry, res, anchor_ts)
        summaries.append(summary)
        mat_rows.append(_maturity_row(rec.name_id, snapshot_ts, expiry, grp, res, summary, model, fit_ts, method,
                                      source, *made_on.get(expiry, (None, None))))
        quote_frames.append(_quote_rows(rec.name_id, snapshot_ts, grp, res))
        logger.info("%s %s: %s, %.0f%% inside of %d, p=%s%s", underlying, expiry, res.status.value,
                    100 * res.pct_inside, res.n_quotes, np.round(res.p, 4),
                    " (anchored)" if anchor_ts else "")

    if mat_rows:
        repo.upsert_maturity_params(pd.DataFrame(mat_rows))
        repo.upsert_fit_quotes(pd.concat(quote_frames, ignore_index=True))
    return FitRunResult(name=underlying, snapshot_ts=snapshot_ts, expiries=summaries,
                        n_quotes=len(frame), duration_sec=time.time() - t0)


def fit_joint(frame: pd.DataFrame, model: DeltaSmileModel, fitter: BidAskFitter, ref: GroupReference,
              joint_fitter: JointFitter | None = None) -> list[tuple]:
    """[(expiry, its quotes, FitResult, None)] sorted by T, from one joint objective."""
    expiries, T = expiries_by_T(frame)
    P0 = start_params(model, frame, expiries, T, ref)
    median, sd = ref.at(T)
    jf = joint_fitter or JointFitter(fitter)
    return [(f.expiry, f.quotes, f.result, None) for f in jf.fit(model, frame, P0, median, sd)]


def fit_independent(frame: pd.DataFrame, model: DeltaSmileModel, fitter: BidAskFitter,
                    prev_by_expiry: dict) -> list[tuple]:
    """[(expiry, its quotes, FitResult, anchor snapshot_ts or None)], each expiry on its own."""
    out = []
    for expiry, grp in frame.groupby("expiry", sort=True):
        grp = grp.reset_index(drop=True)
        prev_row = prev_by_expiry.get(expiry)
        p_prev = None if prev_row is None else np.array([getattr(prev_row, n) for n in SmileParams.NAMES], float)
        p0 = p_prev if p_prev is not None else model.initial_guess(grp)
        res = fitter.fit(model, grp, p0, model.bounds(), p_prev=p_prev, model_penalty=model.positivity_penalty)
        anchor_ts = None if prev_row is None else pd.Timestamp(prev_row.snapshot_ts).to_pydatetime()
        out.append((expiry, grp, res, anchor_ts))
    return out


def group_reference(repo: VolFitterRepository, group: str | None, snapshot_ts: datetime) -> GroupReference:
    """Yesterday's marks: every name's latest fit before the snapshot's day."""
    day = pd.Timestamp(snapshot_ts).normalize().to_pydatetime()
    return GroupReference(repo.fetch_marks(day, config.GROUP_LOOKBACK_DAYS), group)


def _previous_fits(repo: VolFitterRepository, name_id: int, snapshot_ts: datetime) -> dict:
    prev = repo.fetch_previous_fits(name_id, snapshot_ts, config.ANCHOR_MAX_AGE_DAYS)
    return {r.expiry_date: r for r in prev.itertuples()} if len(prev) else {}


def run_unfitted(repo: VolFitterRepository, underlying: str, anchor: bool = True) -> list[FitRunResult]:
    """Fit every not-yet-fitted snapshot oldest first, so each can anchor to the one before."""
    rec = repo.get_name(underlying)
    if rec is None:
        raise UnregisteredNameError(f"'{underlying}' isn't registered")
    return _run_each(repo, underlying, repo.list_unfitted_snapshots(rec.name_id), anchor)


def run_all(repo: VolFitterRepository, underlying: str, anchor: bool = True) -> list[FitRunResult]:
    """Refit every stored snapshot, oldest first (e.g. after the smile model or its width changes)."""
    rec = repo.get_name(underlying)
    if rec is None:
        raise UnregisteredNameError(f"'{underlying}' isn't registered")
    return _run_each(repo, underlying, sorted(repo.list_snapshot_timestamps(rec.name_id)), anchor)


def _run_each(repo: VolFitterRepository, underlying: str, stamps: list[datetime], anchor: bool) -> list[FitRunResult]:
    """One fit per snapshot, oldest first. One that can't be priced as American (taken before any dividends were
    contributed, say) is left as it is; the newest one raises instead, since that's the fit being asked for."""
    out = []
    for ts in stamps:
        try:
            out.append(run_fit(repo, underlying, ts, anchor=anchor))
        except AmericanError as exc:
            if ts == stamps[-1]:
                raise
            logger.warning("%s @ %s left as it is: %s", underlying, ts, exc)
    return out


def run_fit_job(repo: VolFitterRepository, underlying: str, mode: str,
                snapshot_ts: str | datetime | None = None, anchor: bool = True,
                parent_ts: str | datetime | None = None) -> list[FitRunResult]:
    """Entry point for the web fit queue. mode: "latest" | "unfitted" | "all" | "snapshot" (needs snapshot_ts).

    A coupled name (parent_name set) is modelled from its parent instead (orchestration.coupled_run): always
    from the last close, on the parent fit parent_ts (None: its newest). It also takes mode "preview"."""
    if mode not in ("latest", "unfitted", "all", "snapshot", "preview"):
        raise ValueError(f"unknown fit mode '{mode}'")
    if mode == "snapshot" and snapshot_ts is None:
        raise ValueError("mode 'snapshot' needs a snapshot_ts")
    rec = repo.get_name(underlying)
    if rec is not None and rec.parent_name:
        from vol_fitter.orchestration.coupled_run import run_coupled_job
        return run_coupled_job(repo, underlying, mode, parent_ts)
    if mode == "preview":
        raise ValueError("mode 'preview' is for coupled names only")
    if mode == "unfitted":
        return run_unfitted(repo, underlying, anchor=anchor)
    if mode == "all":
        return run_all(repo, underlying, anchor=anchor)
    if mode == "snapshot":
        if snapshot_ts is None:
            raise ValueError("mode 'snapshot' needs a snapshot_ts")
        ts = datetime.fromisoformat(snapshot_ts) if isinstance(snapshot_ts, str) else snapshot_ts
        return [run_fit(repo, underlying, ts, anchor=anchor)]
    if mode == "latest":
        return [run_fit(repo, underlying, None, anchor=anchor)]
    raise ValueError(f"unknown fit mode '{mode}'")


def _summary(expiry, res: FitResult, anchor_ts) -> ExpiryFitSummary:
    cls = res.quotes["classification"]
    return ExpiryFitSummary(
        expiry_date=expiry, status=res.status.value, params=tuple(float(v) for v in res.p),
        n_quotes=res.n_quotes, pct_inside=res.pct_inside,
        n_outliers=int((cls == QuoteClass.OUTLIER.value).sum()),
        n_model_miss=int((cls == QuoteClass.MODEL_MISS.value).sum()),
        anchor_snapshot_ts=anchor_ts, anchor_lambda=res.anchor_lambda, flags=list(res.flags),
    )


def _maturity_row(name_id, snapshot_ts, expiry, grp, res: FitResult, s: ExpiryFitSummary, model, fit_ts,
                  method: str, source: str = "implied", forward: float | None = None,
                  discount: float | None = None) -> dict:
    two = grp["bid_iv"].notna() & grp["ask_iv"].notna() & ~res.quotes["excluded"]
    mid = 0.5 * (grp["bid_iv"] + grp["ask_iv"])
    rmse = float(np.sqrt(np.mean((res.quotes.loc[two, "model_iv"] - mid[two]) ** 2))) if two.any() else None
    unsolved = any(f.startswith("optimizer failed") for f in s.flags)
    flag = UNSOLVED if unsolved else "failed" if s.status != "ok" else ("miss" if s.n_model_miss else "ok")
    p = SmileParams.from_vector(res.p)
    return {
        "name_id": name_id, "snapshot_ts": snapshot_ts, "expiry_date": expiry,
        "sigma_atm": p.sigma_atm, "skew": p.skew, "kappa_put": p.kappa_put, "kappa_call": p.kappa_call,
        "smile_fit_rmse": rmse, "smile_quality_flag": flag, "fit_status": s.status,
        "fit_objective": res.objective, "n_fit_quotes": res.n_quotes, "pct_inside": res.pct_inside,
        "n_outliers": s.n_outliers, "refit": res.p_first is not None,
        "anchor_snapshot_ts": s.anchor_snapshot_ts, "anchor_lambda": res.anchor_lambda,
        "smile_w": model.cfg.sigmoid_w, "fit_method": method, "fit_ts": fit_ts,
        "forward_source": None if source == "implied" else source,
        "fit_forward": forward, "fit_discount_factor": discount,
    }


def _quote_rows(name_id, snapshot_ts, grp, res: FitResult) -> pd.DataFrame:
    q = res.quotes
    return pd.DataFrame({
        "name_id": name_id, "snapshot_ts": snapshot_ts,
        "instrument": grp["instrument"].to_numpy(), "expiry_date": grp["expiry"].to_numpy(),
        "delta": grp["delta"].to_numpy(), "model_iv": q["model_iv"].to_numpy(), "u": q["u"].to_numpy(),
        "v_ask": q["v_ask"].to_numpy(), "v_bid": q["v_bid"].to_numpy(),
        "x_capped": q["x_capped"].to_numpy(), "inside": q["inside"].to_numpy(),
        "classification": q["classification"].to_numpy(), "excluded": q["excluded"].to_numpy(),
    })
