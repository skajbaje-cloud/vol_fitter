"""Stored closing prices, by name and trading day."""
from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import select

from vol_fitter.db.schema_closes import closes


class CloseQueriesMixin:
    """Needs self.engine and self._upsert_df from VolFitterRepository."""

    def save_closes(self, name_id: int, prices: dict[date, float]) -> int:
        df = pd.DataFrame([{"name_id": name_id, "session_date": d, "close": p} for d, p in prices.items()])
        return self._upsert_df(closes, df, key_cols=("name_id", "session_date"))

    def list_closes(self, name_id: int, limit: int = 30) -> dict[date, float]:
        """{session: close}, the newest first."""
        c = closes.c
        q = select(c.session_date, c.close).where(c.name_id == name_id).order_by(c.session_date.desc()).limit(limit)
        with self.engine.connect() as conn:
            return {r.session_date: float(r.close) for r in conn.execute(q)}
