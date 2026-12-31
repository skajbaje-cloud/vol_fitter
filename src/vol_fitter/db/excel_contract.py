"""The read-only contract the SnM workbook (repo snm-pricer) loads from: xl_* views plus their reference tables.

Excel never reads vol_fitter's own tables. It reads these views, and picks the rows as of a time itself:
  xl_fits      one row per fitted expiry of every ok snapshot: smile params, snapshot spot and forward, status
  xl_dynamics  every smile-dynamics estimate; the newest per group (ALL = fallback) is the mark
  xl_rates     zero rates per currency and expiry, by snapshot date        (interim: implied from fitted DFs)
  xl_repos     repo (net carry) per name and expiry, by snapshot           (interim: implied from F / spot)
  xl_divs      discrete cash dividends per name                            (interim: empty)
  xl_calendars sessions per year per exchange calendar
  xl_holidays  weekdays that are not sessions, per calendar
The column names and types of each view are the contract: when the dividends/carry work lands, only the
SQL behind xl_rates, xl_repos and xl_divs changes.

Interim carry: with no dividends, F = S exp((r - q) t), t = calendar days / 365, so the repo q that
reproduces vol_fitter's forward is q = r - ln(F / S) / t, with r the currency average for that date and
expiry (the same row Excel's rate curve has as a pillar, so the forward comes back exactly).

Rates: a currency with a marked discounting spread has the marked curve, SOFR plus the spread, for every name in it.
Repos are worked out against that same curve, so each fit's forward comes back. Days before the first mark use the
first mark. A currency with no marks keeps the average zero rate over its fits.

A fit made on American pricing (maturity_params.forward_source = 'american') gives the forward and discount factor it
was made on, at every expiry: they don't depend on the smile, so also where the smile failed. Its anchor price is the
stock level its options imply, not the stored spot.

A coupled ETF's surface (forward_source = 'marked') gives the forward and discount factor its run stored: its own, from
its contributed dividends and repo at the anchor price. With no snapshot on the day of the close it was run from, the
row is stamped at the close.

xl_divs gives the dividends contributed for a name, once per fitted snapshot from the contribution on. From then on the
name's repos are net of them, so the two always go together. Other names' repos hold their dividend yield.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import delete, text
from sqlalchemy.engine import Engine

from vol_fitter.db.excel_sql import AVERAGE, DF, F, FITTED, LEVEL, MARK, MARKED, MARKED_ROW, RATE_AT_EXPIRY, SPOT, T_CAL, divs_pv
from vol_fitter.db.schema import metadata, xl_ref_calendars, xl_ref_holidays, xl_ref_zone_map
from vol_fitter.logging_setup import get_logger
from vol_fitter.pricing.business_time import (
    WEEKDAY_CALENDAR, ZONE_CALENDARS, sessions_per_year, trading_sessions,
)

logger = get_logger(__name__)

# Option currency by exchange time zone (the zone names are business_time.ZONE_CALENDARS' keys).
ZONE_CCY: dict[str, str] = {
    "America/New_York": "USD", "America/Chicago": "USD",
    "Europe/Berlin": "EUR", "Europe/Paris": "EUR", "Europe/Amsterdam": "EUR", "Europe/Brussels": "EUR",
    "Europe/Rome": "EUR", "Europe/Madrid": "EUR", "Europe/Zurich": "CHF", "Europe/London": "GBP",
    "Asia/Tokyo": "JPY", "Asia/Seoul": "KRW", "Asia/Hong_Kong": "HKD", "Asia/Taipei": "TWD",
    "Asia/Kolkata": "INR", "Australia/Sydney": "AUD",
}

VIEWS: dict[str, str] = {
    "xl_fits": f"""
        SELECT n.name, n.group_name AS grp, COALESCE(z.calendar, 'weekdays') AS calendar, z.ccy,
               m.snapshot_ts, {SPOT} AS anchor_px, m.expiry_date AS expiry, m.T AS t_snap,
               {F} AS f_snap, {DF} AS df_snap,
               m.sigma_atm AS atm, m.skew, m.kappa_put AS k_put, m.kappa_call AS k_call,
               COALESCE(m.smile_w, 0) AS w,
               CASE WHEN m.fit_status = 'ok' THEN COALESCE(m.smile_quality_flag, 'ok') ELSE 'failed' END AS status
        FROM maturity_params m
        JOIN names n ON n.name_id = m.name_id
        JOIN snapshots s ON s.name_id = m.name_id AND s.snapshot_ts = m.snapshot_ts
        LEFT JOIN xl_ref_zone_map z ON z.timezone = n.timezone
        LEFT JOIN {LEVEL} l ON TRUE
        WHERE n.deleted_ts IS NULL AND (s.status = 'ok' OR {MARKED_ROW}) AND m.fit_status IS NOT NULL""",
    "xl_dynamics": """
        SELECT group_name AS grp, created_ts, lam_a, del_a, lam_s, nu_c, nu_p, smile_w
        FROM dynamics_coefs""",
    "xl_rates": AVERAGE + "\n        UNION ALL" + MARKED,
    "xl_repos": f"""
        SELECT n.name, m.snapshot_ts AS as_of_ts, m.expiry_date AS tenor,
               r.rate - LN({F} / ({SPOT} - b.pv)) / ({T_CAL}) AS rate
        FROM names n
        JOIN xl_ref_zone_map z ON z.timezone = n.timezone
        JOIN snapshots s ON s.name_id = n.name_id
        JOIN maturity_params m ON m.name_id = s.name_id AND m.snapshot_ts = s.snapshot_ts
        STRAIGHT_JOIN ({RATE_AT_EXPIRY}) r
          ON r.ccy = z.ccy AND r.day = DATE(m.snapshot_ts) AND r.expiry = m.expiry_date
        LEFT JOIN {LEVEL} l ON TRUE
        LEFT JOIN {MARK} k ON TRUE
        JOIN {divs_pv(SPOT)} a ON TRUE
        JOIN {divs_pv(f"({SPOT} - a.pv)")} b ON TRUE
        WHERE n.deleted_ts IS NULL AND {FITTED} AND {F} > 0 AND s.spot > 0""",
    "xl_divs": f"""
        SELECT n.name, m.snapshot_ts AS as_of_ts, v.ex_date, v.amount
        FROM (SELECT DISTINCT f.name_id, f.snapshot_ts FROM maturity_params f
              JOIN carry_marks c ON c.name_id = f.name_id AND c.snapshot_ts <= f.snapshot_ts
              WHERE f.fit_status = 'ok') m
        JOIN names n ON n.name_id = m.name_id
        JOIN {MARK} k ON TRUE
        JOIN carry_mark_divs v ON v.mark_id = k.mark_id
        WHERE n.deleted_ts IS NULL AND v.ex_date > DATE(m.snapshot_ts)""",
    "xl_calendars": "SELECT calendar, sessions_per_year, last_session FROM xl_ref_calendars",
    "xl_holidays": "SELECT calendar, holiday_date FROM xl_ref_holidays",
}


def holidays(code: str) -> pd.DatetimeIndex:
    """Weekdays from the calendar's first to last session that are not sessions (none for 'weekdays')."""
    if code == WEEKDAY_CALENDAR:
        return pd.DatetimeIndex([])
    sessions = pd.DatetimeIndex(trading_sessions(code))
    weekdays = pd.bdate_range(sessions[0], sessions[-1])
    return weekdays.difference(sessions)


def calendar_codes() -> list[str]:
    return sorted(set(ZONE_CALENDARS.values()) | {WEEKDAY_CALENDAR})


def refresh_reference_tables(engine: Engine) -> None:
    """Rewrite xl_ref_zone_map, xl_ref_calendars and xl_ref_holidays from business_time (idempotent)."""
    metadata.create_all(engine, tables=[xl_ref_zone_map, xl_ref_calendars, xl_ref_holidays])
    zones = [{"timezone": tz, "calendar": cal, "ccy": ZONE_CCY.get(tz)} for tz, cal in ZONE_CALENDARS.items()]
    cals, hols = [], []
    for code in calendar_codes():
        last = pd.Timestamp(trading_sessions(code)[-1]).date()
        cals.append({"calendar": code, "sessions_per_year": sessions_per_year(code), "last_session": last})
        hols += [{"calendar": code, "holiday_date": d.date()} for d in holidays(code)]
    with engine.begin() as conn:
        for table, rows in ((xl_ref_zone_map, zones), (xl_ref_calendars, cals), (xl_ref_holidays, hols)):
            conn.execute(delete(table))
            if rows:
                conn.execute(table.insert(), rows)
    logger.info("xl reference tables: %d zones, %d calendars, %d holidays", len(zones), len(cals), len(hols))


def create_views(engine: Engine) -> None:
    with engine.begin() as conn:
        for name, sql in VIEWS.items():
            conn.execute(text(f"CREATE OR REPLACE VIEW `{name}` AS {sql}"))
    logger.info("xl views created: %s", ", ".join(VIEWS))


def implied_repo(rate: np.ndarray, forward: np.ndarray, spot: np.ndarray, days: np.ndarray) -> np.ndarray:
    """q = r - ln(F / S) / (days / 365): the xl_repos formula, for tests and checks."""
    return np.asarray(rate) - np.log(np.asarray(forward) / np.asarray(spot)) / (np.asarray(days) / 365.0)
