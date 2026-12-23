"""Div repo inputs (discount rates by currency, repo rates and dividends by name), mixed into VolFitterRepository.

Each save is a new version (div_repo_versions) with its rows in the kind's own table; nothing is ever updated.
The version that applies on a date is the newest as_of on or before it, the latest entered winning a tie.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Table, and_, insert, select

from vol_fitter.db import schema

KINDS = ("discount", "repo", "divs")


def _points_table(kind: str) -> Table:
    return {"discount": schema.discount_rates, "repo": schema.repo_rates, "divs": schema.divs}[kind]


def _key(kind: str, key):
    """discount curves are keyed by currency, repo and divs by name_id."""
    v = schema.div_repo_versions.c
    if kind not in KINDS:
        raise ValueError(f"unknown div repo kind '{kind}'")
    return and_(v.kind == kind, v.currency == key) if kind == "discount" else and_(v.kind == kind, v.name_id == key)


class DivRepoQueriesMixin:
    """Needs self.engine from VolFitterRepository."""

    def save_div_repo_version(self, kind: str, key, as_of: date, rows: list[dict], note: str | None = None) -> int:
        """A new version of one curve or dividend list; rows are {tenor_years, rate} or {ex_date, amount, kind}."""
        _key(kind, key)
        values = {"kind": kind, "as_of": as_of, "entered_ts": datetime.now().replace(microsecond=0), "note": note,
                  "currency" if kind == "discount" else "name_id": key}
        with self.engine.begin() as conn:
            version_id = conn.execute(insert(schema.div_repo_versions).values(**values)).inserted_primary_key[0]
            if rows:
                conn.execute(insert(_points_table(kind)), [{**r, "version_id": version_id} for r in rows])
        return int(version_id)

    def list_div_repo_versions(self, kind: str, key) -> list[dict]:
        v = schema.div_repo_versions
        q = select(v).where(_key(kind, key)).order_by(v.c.as_of.desc(), v.c.entered_ts.desc(), v.c.version_id.desc())
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(q)]

    def div_repo_currencies(self) -> list[str]:
        v = schema.div_repo_versions.c
        with self.engine.connect() as conn:
            return [r[0] for r in conn.execute(select(v.currency).where(v.kind == "discount").distinct())]

    def div_repo_version_at(self, kind: str, key, on: date) -> dict | None:
        """The version in force on `on`: newest as_of <= on."""
        return next((r for r in self.list_div_repo_versions(kind, key) if r["as_of"] <= on), None)

    def div_repo_rows(self, kind: str, version_id: int) -> list[dict]:
        t = _points_table(kind)
        order = t.c.ex_date if kind == "divs" else t.c.tenor_years
        cols = [c for c in t.c if c.name not in ("id", "version_id")]
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(select(*cols).where(t.c.version_id == version_id)
                                                           .order_by(order))]
