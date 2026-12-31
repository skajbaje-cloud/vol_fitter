"""Closing prices the coupled ETFs are run from: one row per name and trading day of its market."""
from __future__ import annotations

from sqlalchemy import Column, Date, ForeignKey, Integer, Table

from vol_fitter.db.schema import DOUBLE, metadata

closes = Table(
    "closes",
    metadata,
    Column("name_id", Integer, ForeignKey("names.name_id"), primary_key=True),
    Column("session_date", Date, primary_key=True),
    Column("close", DOUBLE, nullable=False),
)
