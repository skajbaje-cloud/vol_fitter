"""Smile-dynamics reads/writes, mixed into VolFitterRepository."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
from sqlalchemy import and_, func, select

from vol_fitter.db import schema


class DynamicsQueriesMixin:
    """Needs self.engine and self._upsert_df from VolFitterRepository."""

    def fetch_fit_panel(self, since: datetime | None = None, until: datetime | None = None) -> pd.DataFrame:
        """Every expiry of every snapshot of every live quoted name, with its group, forward and fit: the estimator's
        input. Coupled names are left out: their smiles are modelled, not market moves."""
        mp, n = schema.maturity_params, schema.names
        query = (
            select(n.c.name, n.c.group_name, mp.c.snapshot_ts, mp.c.expiry_date, mp.c.T, mp.c.forward,
                   mp.c.fit_status, mp.c.sigma_atm, mp.c.skew, mp.c.kappa_put, mp.c.kappa_call, mp.c.smile_w)
            .select_from(mp.join(n, n.c.name_id == mp.c.name_id))
            .where(n.c.deleted_ts.is_(None), n.c.parent_name.is_(None))
        )
        if since is not None:
            query = query.where(mp.c.snapshot_ts >= since)
        if until is not None:
            query = query.where(mp.c.snapshot_ts <= until)
        return pd.read_sql(query, self.engine)

    def insert_dynamics(self, rows: pd.DataFrame) -> int:
        return self._upsert_df(schema.dynamics_coefs, rows, key_cols=("group_name", "created_ts"))

    def fetch_current_dynamics(self) -> pd.DataFrame:
        """The current mark: each group's newest row."""
        dc = schema.dynamics_coefs
        latest = select(dc.c.group_name, func.max(dc.c.created_ts).label("ts")).group_by(dc.c.group_name).subquery()
        query = (
            select(dc)
            .join(latest, and_(dc.c.group_name == latest.c.group_name, dc.c.created_ts == latest.c.ts))
            .order_by(dc.c.group_name)
        )
        return pd.read_sql(query, self.engine)
