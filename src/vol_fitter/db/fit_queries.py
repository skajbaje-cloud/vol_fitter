"""Smile-fit reads/writes, mixed into VolFitterRepository (kept apart to keep files small)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import and_, case, delete, func, select, update

from vol_fitter.db import schema

# maturity_params' key and what a snapshot writes there; every other column belongs to the fit.
_SNAPPED = ("id", "name_id", "snapshot_ts", "expiry_date", "T", "forward", "discount_factor", "n_strikes_forward", "n_strikes_df",
            "forward_fit_resid", "df_fit_resid")
UNSOLVED = "unsolved"                # maturity_params.smile_quality_flag of a fit whose optimizer didn't converge


class FitQueriesMixin:
    """Needs self.engine and self._upsert_df from VolFitterRepository."""

    def upsert_fit_quotes(self, df: pd.DataFrame) -> int:
        return self._upsert_df(schema.fit_quotes, df, key_cols=("name_id", "snapshot_ts", "instrument"))

    def replace_fit(self, name_id: int, snapshot_ts: datetime, df: pd.DataFrame) -> int:
        """Store df (maturity_params rows, one per expiry) as the snapshot's whole fit, leaving nothing of an earlier one.

        An expiry not in df that was snapped (it has quotes) keeps its row without a fit; one that only a coupled run had
        put there goes. Per-quote results go too: they are an earlier fit's. All in one transaction.
        """
        mp, fq, rq = schema.maturity_params, schema.fit_quotes, schema.raw_quotes
        at = lambda t: and_(t.c.name_id == name_id, t.c.snapshot_ts == snapshot_ts)
        snapped = select(rq.c.expiry_date).where(at(rq), rq.c.expiry_date == mp.c.expiry_date).correlate(mp).exists()
        with self.engine.begin() as conn:
            conn.execute(delete(mp).where(at(mp), mp.c.fit_method == "coupled", ~snapped))
            conn.execute(update(mp).where(at(mp)).values({c.name: None for c in mp.columns if c.name not in _SNAPPED}))
            conn.execute(delete(fq).where(at(fq)))
            return self._upsert_df(mp, df, ("name_id", "snapshot_ts", "expiry_date"), conn)

    def fetch_fit_quotes(self, name_id: int, snapshot_ts: datetime, expiry_date: date | None = None) -> pd.DataFrame:
        fq = schema.fit_quotes
        query = select(fq).where(fq.c.name_id == name_id, fq.c.snapshot_ts == snapshot_ts)
        if expiry_date is not None:
            query = query.where(fq.c.expiry_date == expiry_date)
        return pd.read_sql(query, self.engine)

    def fetch_fit_spreads(self, name_id: int, snapshot_ts: datetime) -> pd.DataFrame:
        """The two-sided quotes a fit kept: expiry_date, delta, u, and the bid and ask vols as snapped."""
        fq, rq = schema.fit_quotes, schema.raw_quotes
        same = and_(rq.c.name_id == fq.c.name_id, rq.c.snapshot_ts == fq.c.snapshot_ts, rq.c.instrument == fq.c.instrument)
        query = (select(fq.c.expiry_date, fq.c.delta, fq.c.u, rq.c.bid_iv, rq.c.ask_iv).select_from(fq.join(rq, same))
                 .where(fq.c.name_id == name_id, fq.c.snapshot_ts == snapshot_ts, fq.c.u.is_not(None), fq.c.excluded.is_(False)))
        return pd.read_sql(query, self.engine)

    def list_fitted_snapshots(self, name_id: int, limit: int = 40) -> list[datetime]:
        """Snapshots with a smile fit on any expiry, ok or not, newest first."""
        mp = schema.maturity_params
        query = (select(mp.c.snapshot_ts).where(mp.c.name_id == name_id, mp.c.fit_status.is_not(None))
                 .group_by(mp.c.snapshot_ts).order_by(mp.c.snapshot_ts.desc()).limit(limit))
        with self.engine.connect() as conn:
            return [r.snapshot_ts for r in conn.execute(query)]

    def fetch_previous_fits(self, name_id: int, before_ts: datetime, max_age_days: float) -> pd.DataFrame:
        """Latest successful fit per expiry strictly before before_ts, no older than max_age_days.

        One row per expiry_date with snapshot_ts and the four smile params.
        """
        mp = schema.maturity_params
        query = (
            select(mp.c.expiry_date, mp.c.snapshot_ts, mp.c.sigma_atm, mp.c.skew, mp.c.kappa_put, mp.c.kappa_call)
            .where(
                mp.c.name_id == name_id,
                mp.c.snapshot_ts < before_ts,
                mp.c.snapshot_ts >= before_ts - timedelta(days=max_age_days),
                mp.c.fit_status == "ok",
            )
            .order_by(mp.c.snapshot_ts.desc())
        )
        df = pd.read_sql(query, self.engine)
        return df.drop_duplicates("expiry_date", keep="first").reset_index(drop=True)

    def fetch_marks(self, before: datetime, lookback_days: float) -> pd.DataFrame:
        """Every quoted name's latest fit strictly before `before` (within lookback_days): one row per ok expiry.

        Coupled names are left out: their surfaces are modelled, so they mustn't move the group's marks.

        Columns: name_id, group_name, snapshot_ts, T, skew, kappa_put, kappa_call, pct_inside.
        """
        mp, n = schema.maturity_params, schema.names
        query = (
            select(mp.c.name_id, n.c.group_name, mp.c.snapshot_ts, mp.c.T, mp.c.skew, mp.c.kappa_put,
                   mp.c.kappa_call, mp.c.pct_inside)
            .select_from(mp.join(n, n.c.name_id == mp.c.name_id))
            .where(mp.c.snapshot_ts < before, mp.c.snapshot_ts >= before - timedelta(days=lookback_days),
                   mp.c.fit_status == "ok", n.c.deleted_ts.is_(None), n.c.parent_name.is_(None))
        )
        df = pd.read_sql(query, self.engine)
        if df.empty:
            return df
        latest = df.groupby("name_id")["snapshot_ts"].transform("max")
        return df[df["snapshot_ts"] == latest].reset_index(drop=True)

    def fetch_param_history(self, name_id: int, start: datetime | None = None,
                            end: datetime | None = None) -> pd.DataFrame:
        """Forward, discount factor and smile params of every expiry of every snapshot in [start, end]."""
        mp = schema.maturity_params
        query = select(
            mp.c.snapshot_ts, mp.c.expiry_date, mp.c.T, mp.c.forward, mp.c.discount_factor, mp.c.fit_status,
            mp.c.smile_quality_flag, mp.c.pct_inside, mp.c.sigma_atm, mp.c.skew, mp.c.kappa_put, mp.c.kappa_call, mp.c.smile_w,
        ).where(mp.c.name_id == name_id)
        if start is not None:
            query = query.where(mp.c.snapshot_ts >= start)
        if end is not None:
            query = query.where(mp.c.snapshot_ts <= end)
        return pd.read_sql(query.order_by(mp.c.snapshot_ts, mp.c.expiry_date), self.engine)

    def list_unfitted_snapshots(self, name_id: int) -> list[datetime]:
        """Snapshots with forwards but no smile fit on any expiry yet, oldest first."""
        mp = schema.maturity_params
        query = (
            select(mp.c.snapshot_ts).where(mp.c.name_id == name_id)
            .group_by(mp.c.snapshot_ts)
            .having(func.count(mp.c.fit_status) == 0)   # COUNT(col) skips NULLs
            .order_by(mp.c.snapshot_ts)
        )
        with self.engine.connect() as conn:
            return [r.snapshot_ts for r in conn.execute(query)]

    def fit_coverage(self) -> pd.DataFrame:
        """One row per (name, snapshot): how many expiries are fitted, how well, and when."""
        mp, n = schema.maturity_params, schema.names
        query = (
            select(
                n.c.name, mp.c.snapshot_ts,
                func.count().label("n_expiries"),
                func.count(mp.c.fit_status).label("n_fitted"),
                func.sum(case((mp.c.fit_status == "ok", 1), else_=0)).label("n_ok"),
                func.avg(mp.c.pct_inside).label("mean_pct_inside"),
                func.min(mp.c.pct_inside).label("min_pct_inside"),
                func.sum(mp.c.n_outliers).label("n_outliers"),
                func.max(mp.c.fit_ts).label("last_fit_ts"),
            )
            .select_from(mp.join(n, n.c.name_id == mp.c.name_id))
            .where(n.c.deleted_ts.is_(None))
            .group_by(n.c.name, mp.c.snapshot_ts)
            .order_by(n.c.name, mp.c.snapshot_ts.desc())
        )
        return pd.read_sql(query, self.engine)
