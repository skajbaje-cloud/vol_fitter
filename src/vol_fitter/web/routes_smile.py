"""One expiry's smile: every quote's bid/ask IV and delta, plus that expiry's fit params.

forward: implied (as snapped) | div_repo (built from the snapshot's spot and the name's div repo, IVs recomputed) |
american (early exercise taken out, IVs from the tree); left out, what the expiry was fitted on, or what the name's fits
use if it isn't fitted. An unfitted snapshot that can't be priced as American is shown as snapped, and says so.
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query

from vol_fitter import config
from vol_fitter.american.models import AmericanError
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.div_repo import DivRepoError
from vol_fitter.div_repo.source import fit_source, on_forward
from vol_fitter.orchestration.fit_run import default_fit_config
from vol_fitter.smile import FitFrameBuilder
from vol_fitter.web.deps import get_repo, require_name
from vol_fitter.web.schemas import MaturityParamsOut, SmileOut, SmileQuotes

router = APIRouter(prefix="/api", tags=["smile"])

_QUOTE_FIELDS = ["strike", "is_call", "bid", "ask", "bid_iv", "ask_iv", "bid_delta", "ask_delta", "fwd_delta"]


def _nullable(values: pd.Series) -> list:
    # JSON has no NaN; MySQL NULLs arrive from pandas as NaN.
    return values.astype(object).where(values.notna(), None).tolist()


@router.get("/smile", response_model=SmileOut)
def get_smile(
    name: str,
    snapshot_ts: datetime,
    expiry: date = Query(...),
    forward: str | None = Query(None, pattern="^(implied|div_repo|american)$"),
    repo: VolFitterRepository = Depends(get_repo),
) -> SmileOut:
    record = require_name(repo, name)
    params = repo.fetch_maturity_params(record.name_id, snapshot_ts, expiry)
    if params.empty:
        raise HTTPException(status_code=404, detail=f"No data for {name} @ {snapshot_ts} expiring {expiry}.")
    quotes = repo.fetch_quotes(record.name_id, snapshot_ts, expiry).sort_values(["strike", "is_call"])
    snapshot = repo.fetch_snapshot(record.name_id, snapshot_ts) or {}
    implied = {k: v for k, v in zip(params.columns, _nullable(params.iloc[0]))}
    fitted = implied.get("fit_status") is not None
    asked = forward or ((implied.get("forward_source") or "implied") if fitted else None)
    try:
        try:
            source = asked or fit_source(record)
            quotes, params, _ = on_forward(repo, record, snapshot_ts, quotes, params, source)
        except AmericanError:
            if asked:
                raise
            source = "implied"
    except DivRepoError as e:
        raise HTTPException(status_code=400, detail=str(e))
    quotes = quotes.sort_values(["strike", "is_call"])

    p = {k: v for k, v in zip(params.columns, _nullable(params.iloc[0]))}
    quotes["is_call"] = quotes["is_call"].astype(bool)
    DF = p.get("discount_factor")
    quotes["fwd_delta"] = FitFrameBuilder().forward_call_delta(quotes, DF if DF is not None else float("nan"))
    return SmileOut(
        name=name,
        snapshot_ts=snapshot_ts,
        expiry=expiry,
        T=p.get("T"),
        spot=snapshot.get("spot"),
        h_min=default_fit_config().h_min,
        model_w=config.SMILE_SIGMOID_W,
        params=MaturityParamsOut(**{k: p.get(k) for k in MaturityParamsOut.model_fields}),
        quotes=SmileQuotes(**{f: _nullable(quotes[f]) if f != "is_call" else quotes[f].tolist() for f in _QUOTE_FIELDS}),
        forward_source=source, implied_forward=implied.get("forward"),
        implied_discount_factor=implied.get("discount_factor"),
    )
