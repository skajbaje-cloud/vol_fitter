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
was made on, at every expiry: they don't depend on the smile, so also where the smile failed.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import delete, text
from sqlalchemy.engine import Engine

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

RATE_MIN_DAYS = 7              # shorter expiries give a too-noisy rate from one discount factor
RATE_BAND = (-0.05, 0.25)      # implied rates outside this are bad discount-factor fits, left out

_T_CAL = "DATEDIFF(m.expiry_date, DATE(m.snapshot_ts)) / 365"
_AMERICAN = "m.forward_source = 'american'"
_F = f"(CASE WHEN {_AMERICAN} THEN m.fit_forward ELSE m.forward END)"
_DF = f"(CASE WHEN {_AMERICAN} THEN m.fit_discount_factor ELSE m.discount_factor END)"
_RATE = f"-LN(m.discount_factor) / ({_T_CAL})"
_FITTED = f"(m.fit_status = 'ok' OR ({_AMERICAN} AND m.fit_forward > 0))"
_HAS_MARK = "EXISTS (SELECT 1 FROM discount_spread_marks k WHERE k.currency = z.ccy)"

_AVERAGE = f"""
        SELECT z.ccy, DATE(m.snapshot_ts) AS as_of_date, m.expiry_date AS tenor, AVG({_RATE}) AS rate
        FROM maturity_params m
        JOIN names n ON n.name_id = m.name_id
        JOIN xl_ref_zone_map z ON z.timezone = n.timezone
        WHERE n.deleted_ts IS NULL AND m.fit_status = 'ok' AND m.discount_factor > 0
          AND DATEDIFF(m.expiry_date, DATE(m.snapshot_ts)) >= {RATE_MIN_DAYS}
          AND {_RATE} BETWEEN {RATE_BAND[0]} AND {RATE_BAND[1]}
          AND NOT {_HAS_MARK}
        GROUP BY z.ccy, DATE(m.snapshot_ts), m.expiry_date"""

# One curve per day a rate curve was snapped or a spread was marked: the last of each in force that day. The spread is
# linear between its points and flat beyond them, as in rates.curve_view.
_MARKED = """
        SELECT c.currency AS ccy, d.day AS as_of_date, p.maturity AS tenor,
               p.zero_rate + COALESCE(lo.spread + (hi.spread - lo.spread) * (p.tenor_years - lo.tenor_years)
                                      / NULLIF(hi.tenor_years - lo.tenor_years, 0), lo.spread, hi.spread) AS rate
        FROM rate_curves c
        JOIN (SELECT curve_id, DATE(snap_ts) AS day FROM rate_curve_snaps WHERE status = 'ok'
              UNION SELECT c2.curve_id, DATE(k2.applies_from) FROM discount_spread_marks k2
                    JOIN rate_curves c2 ON c2.currency = k2.currency) d ON d.curve_id = c.curve_id
        JOIN LATERAL (SELECT snap_id FROM rate_curve_snaps WHERE curve_id = c.curve_id AND status = 'ok'
                      AND DATE(snap_ts) <= d.day ORDER BY snap_ts DESC, snap_id DESC LIMIT 1) s ON TRUE
        JOIN LATERAL (SELECT mark_id FROM discount_spread_marks WHERE currency = c.currency AND clearing_house = 'OCC'
                      ORDER BY DATE(applies_from) > d.day,
                               ABS(TIMESTAMPDIFF(SECOND, applies_from, d.day + INTERVAL 1 DAY)), mark_id DESC
                      LIMIT 1) k ON TRUE
        JOIN rate_curve_points p ON p.snap_id = s.snap_id AND p.maturity > d.day
        LEFT JOIN LATERAL (SELECT tenor_years, spread FROM discount_spread_points WHERE mark_id = k.mark_id
                           AND tenor_years <= p.tenor_years ORDER BY tenor_years DESC LIMIT 1) lo ON TRUE
        LEFT JOIN LATERAL (SELECT tenor_years, spread FROM discount_spread_points WHERE mark_id = k.mark_id
                           AND tenor_years >= p.tenor_years ORDER BY tenor_years LIMIT 1) hi ON TRUE
        WHERE c.is_default"""

# The curve's rate at each fitted expiry, read as the workbook reads it: linear in rate between pillars, flat beyond.
# A fit uses the last curve day up to its own; fits from before the first curve use the first. xl_repos joins it with
# STRAIGHT_JOIN, right after the fits: in the other order MySQL takes 30 s instead of 2.
_RATE_AT_EXPIRY = f"""
            SELECT e.ccy, e.day, e.expiry,
                   IF(c.next_tenor IS NULL OR e.expiry <= c.tenor, c.rate,
                      c.rate + (c.next_rate - c.rate) * DATEDIFF(e.expiry, c.tenor)
                               / DATEDIFF(c.next_tenor, c.tenor)) AS rate
            FROM (SELECT DISTINCT z.ccy, DATE(m.snapshot_ts) AS day, m.expiry_date AS expiry
                  FROM maturity_params m
                  JOIN names n ON n.name_id = m.name_id
                  JOIN xl_ref_zone_map z ON z.timezone = n.timezone
                  WHERE {_HAS_MARK} AND DATEDIFF(m.expiry_date, DATE(m.snapshot_ts)) >= {RATE_MIN_DAYS}) e
            JOIN (SELECT ccy, as_of_date, LEAD(as_of_date) OVER w AS next_day, ROW_NUMBER() OVER w AS i
                  FROM (SELECT DISTINCT ccy, as_of_date FROM xl_rates) x
                  WINDOW w AS (PARTITION BY ccy ORDER BY as_of_date)) d
              ON d.ccy = e.ccy AND (e.day >= d.as_of_date OR d.i = 1) AND (e.day < d.next_day OR d.next_day IS NULL)
            JOIN (SELECT ccy, as_of_date, tenor, rate, LEAD(tenor) OVER w AS next_tenor, LEAD(rate) OVER w AS next_rate,
                         ROW_NUMBER() OVER w AS i
                  FROM xl_rates WINDOW w AS (PARTITION BY ccy, as_of_date ORDER BY tenor)) c
              ON c.ccy = d.ccy AND c.as_of_date = d.as_of_date
              AND (e.expiry >= c.tenor OR c.i = 1) AND (e.expiry < c.next_tenor OR c.next_tenor IS NULL)
            UNION ALL
            SELECT z.ccy, z.as_of_date, z.tenor, z.rate FROM xl_rates z WHERE NOT {_HAS_MARK}"""


VIEWS: dict[str, str] = {
    "xl_fits": f"""
        SELECT n.name, n.group_name AS grp, COALESCE(z.calendar, 'weekdays') AS calendar, z.ccy,
               m.snapshot_ts, s.spot AS anchor_px, m.expiry_date AS expiry, m.T AS t_snap,
               {_F} AS f_snap, {_DF} AS df_snap,
               m.sigma_atm AS atm, m.skew, m.kappa_put AS k_put, m.kappa_call AS k_call,
               COALESCE(m.smile_w, 0) AS w,
               CASE WHEN m.fit_status = 'ok' THEN COALESCE(m.smile_quality_flag, 'ok') ELSE 'failed' END AS status
        FROM maturity_params m
        JOIN names n ON n.name_id = m.name_id
        JOIN snapshots s ON s.name_id = m.name_id AND s.snapshot_ts = m.snapshot_ts
        LEFT JOIN xl_ref_zone_map z ON z.timezone = n.timezone
        WHERE n.deleted_ts IS NULL AND s.status = 'ok' AND m.fit_status IS NOT NULL""",
    "xl_dynamics": """
        SELECT group_name AS grp, created_ts, lam_a, del_a, lam_s, nu_c, nu_p, smile_w
        FROM dynamics_coefs""",
    "xl_rates": _AVERAGE + "\n        UNION ALL" + _MARKED,
    "xl_repos": f"""
        SELECT n.name, m.snapshot_ts AS as_of_ts, m.expiry_date AS tenor,
               r.rate - LN({_F} / s.spot) / ({_T_CAL}) AS rate
        FROM names n
        JOIN xl_ref_zone_map z ON z.timezone = n.timezone
        JOIN snapshots s ON s.name_id = n.name_id
        JOIN maturity_params m ON m.name_id = s.name_id AND m.snapshot_ts = s.snapshot_ts
        STRAIGHT_JOIN ({_RATE_AT_EXPIRY}) r
          ON r.ccy = z.ccy AND r.day = DATE(m.snapshot_ts) AND r.expiry = m.expiry_date
        WHERE n.deleted_ts IS NULL AND {_FITTED} AND {_F} > 0 AND s.spot > 0""",
    "xl_divs": """
        SELECT CAST(NULL AS CHAR(32)) AS name, CAST(NULL AS DATETIME) AS as_of_ts,
               CAST(NULL AS DATE) AS ex_date, CAST(NULL AS DOUBLE) AS amount
        FROM DUAL WHERE FALSE""",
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
