"""Request batches and the carry snap, mixed into VolFitterRepository (kept apart to keep files small)."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
from sqlalchemy import select

from vol_fitter.db import schema


class CarryQueriesMixin:
    """Needs self.engine and self._upsert_df from VolFitterRepository."""

    def upsert_snapshot_batches(self, df: pd.DataFrame) -> int:
        return self._upsert_df(schema.snapshot_batches, df, key_cols=("name_id", "snapshot_ts", "batch_no"))

    def insert_carry_quotes(self, df: pd.DataFrame) -> int:
        return self._upsert_df(schema.carry_quotes, df, key_cols=("name_id", "snapshot_ts", "instrument"))

    def upsert_carry_maturities(self, df: pd.DataFrame) -> int:
        return self._upsert_df(schema.carry_maturities, df, key_cols=("name_id", "snapshot_ts", "expiry_date"))

    def fetch_carry_maturities(self, name_id: int, snapshot_ts: datetime) -> pd.DataFrame:
        cm = schema.carry_maturities
        query = (select(cm).where(cm.c.name_id == name_id, cm.c.snapshot_ts == snapshot_ts)
                 .order_by(cm.c.expiry_date))
        return pd.read_sql(query, self.engine)

    def fetch_snapshot_batches(self, name_id: int, snapshot_ts: datetime) -> pd.DataFrame:
        sb = schema.snapshot_batches
        query = (select(sb).where(sb.c.name_id == name_id, sb.c.snapshot_ts == snapshot_ts)
                 .order_by(sb.c.batch_no))
        return pd.read_sql(query, self.engine)
