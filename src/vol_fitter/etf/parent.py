"""The parent's side of a coupled fit: its fitted monthlies, carry and session calendar at one snapshot.

Its carry follows the forward its monthlies were fitted on: a div repo fit brings its marked discount curve, repo and
dividends along (vol_fitter.etf.grid.Carry.from_div_repo); an implied or American fit, the monthlies' forwards."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from vol_fitter.coupling.models import CouplingError
from vol_fitter.db.repository import VolFitterRepository
from vol_fitter.etf.grid import MonthlyFit
from vol_fitter.pricing.business_time import calendar_code, trading_sessions
from vol_fitter.snapshot.expiry_filter import filter_expiries

PARAMS = ("sigma_atm", "skew", "kappa_put", "kappa_call")


@dataclass(frozen=True)
class ParentFit:
    name: str
    snapshot_ts: datetime
    spot: float
    timezone: str | None
    fits: list[MonthlyFit]           # its monthlies in order, as far as each is fitted ok with no month missing
    div_repo: object | None = None   # the DivRepo its monthlies were fitted on; None: fitted on the implied forward

    @property
    def asof(self) -> date:
        return self.snapshot_ts.date()


def latest_fitted_ts(repo: VolFitterRepository, name_id: int, at_or_before: datetime | None = None) -> datetime:
    """The parent's newest snapshot with any ok fit (taken no later than at_or_before, if given)."""
    for ts in repo.list_snapshot_timestamps(name_id):
        if at_or_before is not None and pd.Timestamp(ts) > pd.Timestamp(at_or_before):
            continue
        if (repo.fetch_maturity_params(name_id, ts)["fit_status"] == "ok").any():
            return pd.Timestamp(ts).to_pydatetime()
    raise CouplingError("the parent has no snapshot with an ok fit")


def monthly_fits(df: pd.DataFrame, timezone: str | None) -> list[MonthlyFit]:
    """The monthly expiries in order, stopping at the first one not fitted ok or a skipped month."""
    rows = filter_expiries(df, "monthly", timezone, col="expiry_date").sort_values("expiry_date")
    out: list[MonthlyFit] = []
    for r in rows.itertuples():
        d = pd.Timestamp(r.expiry_date).date()
        if r.fit_status != "ok" or (out and (d.year * 12 + d.month) - (out[-1].expiry.year * 12 + out[-1].expiry.month) != 1):
            break
        out.append(MonthlyFit(d, float(r.T), float(r.forward), float(r.discount_factor),
                              tuple(float(getattr(r, p)) for p in PARAMS), float(r.smile_w or 0.0)))
    return out


def load_parent(repo: VolFitterRepository, name: str, snapshot_ts: datetime | None = None) -> ParentFit:
    rec = repo.get_name(name)
    if rec is None:
        raise CouplingError(f"parent '{name}' isn't registered")
    ts = snapshot_ts or latest_fitted_ts(repo, rec.name_id)
    df = repo.fetch_maturity_params(rec.name_id, ts)
    snap = repo.fetch_snapshot(rec.name_id, ts)
    if df.empty or not snap or snap.get("spot") is None:
        raise CouplingError(f"no fitted snapshot of {name} at {ts}")
    dr = None
    if "fit_forward" in df:                          # an American fit's smiles are on the forward it recorded
        on = df["forward_source"] == "american"
        df.loc[on, ["forward", "discount_factor"]] = df.loc[on, ["fit_forward", "fit_discount_factor"]].to_numpy()
    if "forward_source" in df and (df["forward_source"] == "div_repo").any():   # fitted on its div repo forward
        from vol_fitter.div_repo.source import on_forward
        _, df, dr = on_forward(repo, rec, pd.Timestamp(ts).to_pydatetime(), pd.DataFrame(), df, "div_repo")
    fits = monthly_fits(df, rec.timezone)
    if not fits:
        raise CouplingError(f"{name} @ {ts}: its first monthly isn't fitted ok")
    return ParentFit(name, pd.Timestamp(ts).to_pydatetime(), float(snap["spot"]), rec.timezone, fits, dr)


def preceding_session(timezone: str | None):
    """d -> d if it's a session of the market of `timezone`, else the session before (Mon-Fri past the calendar)."""
    sessions = trading_sessions(calendar_code(timezone))
    last = sessions[-1].astype(object)

    def session(d: date) -> date:
        if d > last:
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            return d
        return sessions[int(np.searchsorted(sessions, np.datetime64(d, "D"), side="right")) - 1].astype(object)
    return session
