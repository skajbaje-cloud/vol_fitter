"""Put a snapshot on the forward a fit or a view asks for: implied (as stored), div repo (built here), American or marked.

The stored quotes keep their implied-forward IVs. On div repo, every expiry's forward and discount factor are
rebuilt from the snapshot's own spot and the div repo in force on its date, and the quotes' IVs and deltas are
recomputed from them; nothing is written back. American does the same from vol_fitter.american: forwards with early
exercise taken out, and vols from the tree. Marked is a coupled ETF's: the forward its run stored with the surface, from
the dividends and repo contributed for it.
"""
from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd

from vol_fitter.american.models import AmericanError
from vol_fitter.american.source import on_american
from vol_fitter.db.models import NameRecord
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.div_repo.models import FORWARD_SOURCES, Curve, Div, DivRepo, DivRepoError
from vol_fitter.pricing.black76_pricer import Black76Pricer
from vol_fitter.pricing.models import ForwardResult


def check_source(source: str | None) -> str:
    source = source or "implied"
    if source not in FORWARD_SOURCES:
        raise DivRepoError(f"unknown forward source '{source}' ({' | '.join(FORWARD_SOURCES)})")
    return source


def fit_source(rec: NameRecord) -> str:
    """What the name's fits are made on: its forward setting, or American pricing if its options are American and the
    name doesn't force European."""
    if rec.force_european:
        return check_source(rec.forward_source)
    if rec.exercise_style is None:
        raise AmericanError(f"LSEG hasn't said yet whether {rec.name}'s options are American or European. "
                            "Snapshot it once, or force the European pricer.")
    return "american" if rec.exercise_style == "A" else check_source(rec.forward_source)


def load_div_repo(repo: VolFitterRepository, rec: NameRecord, on: date) -> DivRepo:
    """The div repo in force on `on`. A discount curve is required; no repo means zero repo, no divs means none."""
    if not rec.currency:
        raise DivRepoError(f"{rec.name} has no currency set, so no discount curve to use")
    disc = repo.div_repo_version_at("discount", rec.currency, on)
    if disc is None:
        raise DivRepoError(f"no {rec.currency} discount curve as of {on}")
    rv = repo.div_repo_version_at("repo", rec.name_id, on)
    dv = repo.div_repo_version_at("divs", rec.name_id, on)
    divs = tuple(Div(r["ex_date"], float(r["amount"]), r["kind"])
                 for r in (repo.div_repo_rows("divs", dv["version_id"]) if dv else []))
    return DivRepo(
        asof=on, currency=rec.currency,
        discount=Curve.of(repo.div_repo_rows("discount", disc["version_id"]), disc["version_id"]),
        repo=Curve.of(repo.div_repo_rows("repo", rv["version_id"]), rv["version_id"]) if rv else Curve.zero(),
        divs=divs, divs_version_id=dv["version_id"] if dv else None)


def div_repo_maturities(dr: DivRepo, spot: float, mats: pd.DataFrame) -> pd.DataFrame:
    """mats with forward and discount_factor replaced by the div repo's at `spot`."""
    out = mats.copy()
    expiries = pd.to_datetime(out["expiry_date"]).values.astype("datetime64[D]")
    out["forward"] = dr.forward(spot, expiries)
    out["discount_factor"] = dr.discount_factor(expiries)
    return out


def reprice(quotes: pd.DataFrame, mats: pd.DataFrame) -> pd.DataFrame:
    """quotes' IVs and greeks recomputed on mats' forward and discount factor (vol time T from mats)."""
    if quotes.empty:
        return quotes
    fwds = [ForwardResult(r.expiry_date, float(r.T), float(r.forward), float(r.discount_factor), 0, 0,
                          float("nan"), float("nan")) for r in mats.itertuples()]
    out = Black76Pricer().price_quotes(quotes, fwds)
    return out.drop(columns=["forward", "discount_factor"])


def on_forward(repo: VolFitterRepository, rec: NameRecord, snapshot_ts: datetime, quotes: pd.DataFrame,
               mats: pd.DataFrame, source: str | None) -> tuple[pd.DataFrame, pd.DataFrame, DivRepo | None]:
    """(quotes, maturities, the div repo used or None) on the asked forward."""
    if check_source(source) == "implied":
        return quotes, mats, None
    if source == "american":
        return *on_american(repo, rec, snapshot_ts, quotes, mats), None
    if source == "marked":
        mats = mats.assign(forward=mats["fit_forward"], discount_factor=mats["fit_discount_factor"])
        return reprice(quotes, mats), mats, None
    snap = repo.fetch_snapshot(rec.name_id, snapshot_ts) or {}
    spot = snap.get("spot")
    if spot is None or not np.isfinite(spot):
        raise DivRepoError(f"{rec.name} @ {snapshot_ts} has no spot to build a div repo forward from")
    dr = load_div_repo(repo, rec, pd.Timestamp(snapshot_ts).date())
    mats = div_repo_maturities(dr, float(spot), mats)
    return reprice(quotes, mats), mats, dr
