"""SQL pieces of the xl_* views (see excel_contract.py): rate curves, contributed dividends and each fit's stock level."""
from __future__ import annotations

RATE_MIN_DAYS = 7              # shorter expiries give a too-noisy rate from one discount factor
RATE_BAND = (-0.05, 0.25)      # implied rates outside this are bad discount-factor fits, left out

T_CAL = "DATEDIFF(m.expiry_date, DATE(m.snapshot_ts)) / 365"
AMERICAN = "m.forward_source = 'american'"
MARKED_ROW = "m.forward_source = 'marked'"          # a coupled ETF's surface, on its contributed dividends and repo
RECORDED = f"({AMERICAN} OR {MARKED_ROW})"           # the fit's own forward and discount factor are stored with it
F = f"(CASE WHEN {RECORDED} THEN m.fit_forward ELSE m.forward END)"
DF = f"(CASE WHEN {RECORDED} THEN m.fit_discount_factor ELSE m.discount_factor END)"
RATE = f"-LN(m.discount_factor) / ({T_CAL})"
FITTED = f"(m.fit_status = 'ok' OR ({AMERICAN} AND m.fit_forward > 0))"
HAS_MARK = "EXISTS (SELECT 1 FROM discount_spread_marks k WHERE k.currency = z.ccy)"

AVERAGE = f"""
        SELECT z.ccy, DATE(m.snapshot_ts) AS as_of_date, m.expiry_date AS tenor, AVG({RATE}) AS rate
        FROM maturity_params m
        JOIN names n ON n.name_id = m.name_id
        JOIN xl_ref_zone_map z ON z.timezone = n.timezone
        WHERE n.deleted_ts IS NULL AND m.fit_status = 'ok' AND m.discount_factor > 0
          AND DATEDIFF(m.expiry_date, DATE(m.snapshot_ts)) >= {RATE_MIN_DAYS}
          AND {RATE} BETWEEN {RATE_BAND[0]} AND {RATE_BAND[1]}
          AND NOT {HAS_MARK}
        GROUP BY z.ccy, DATE(m.snapshot_ts), m.expiry_date"""

# One curve per day a rate curve was snapped or a spread was marked: the last of each in force that day. The spread is
# linear between its points and flat beyond them, as in rates.curve_view.
MARKED = """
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
RATE_AT_EXPIRY = f"""
            SELECT e.ccy, e.day, e.expiry,
                   IF(c.next_tenor IS NULL OR e.expiry <= c.tenor, c.rate,
                      c.rate + (c.next_rate - c.rate) * DATEDIFF(e.expiry, c.tenor)
                               / DATEDIFF(c.next_tenor, c.tenor)) AS rate
            FROM (SELECT DISTINCT z.ccy, DATE(m.snapshot_ts) AS day, m.expiry_date AS expiry
                  FROM maturity_params m
                  JOIN names n ON n.name_id = m.name_id
                  JOIN xl_ref_zone_map z ON z.timezone = n.timezone
                  WHERE {HAS_MARK} AND DATEDIFF(m.expiry_date, DATE(m.snapshot_ts)) >= {RATE_MIN_DAYS}) e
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
            SELECT z.ccy, z.as_of_date, z.tenor, z.rate FROM xl_rates z WHERE NOT {HAS_MARK}"""

# What the options say the stock was worth at a fit on American pricing: its nearest expiry's forward brought back at SOFR
# plus the contributed repo: the fit discounts at SOFR plus the spread in force, which comes off again. The stored spot can lag the option quotes, and a repo worked out against a lagging spot
# puts every forward off once the workbook moves to a live price.
LEVEL = """LATERAL (
            SELECT e.fit_forward * EXP(LN(e.fit_discount_factor) + (COALESCE((SELECT p.spread FROM discount_spread_points p
                       WHERE p.mark_id = (SELECT d.mark_id FROM discount_spread_marks d JOIN names w ON w.currency = d.currency
                                          WHERE w.name_id = e.name_id AND d.clearing_house = 'OCC' AND d.applies_from <= e.snapshot_ts
                                          ORDER BY d.applies_from DESC, d.mark_id DESC LIMIT 1)
                       ORDER BY p.tenor_years LIMIT 1), 0) - k.repo)
                       * DATEDIFF(e.expiry_date, DATE(e.snapshot_ts)) / 365)
                   + COALESCE((SELECT SUM(v.amount) FROM carry_mark_divs v WHERE v.mark_id = k.mark_id
                               AND v.ex_date > DATE(e.snapshot_ts) AND v.ex_date <= e.expiry_date), 0) AS level
            FROM carry_marks k
            JOIN maturity_params e ON e.name_id = k.name_id
            WHERE k.name_id = m.name_id AND k.snapshot_ts <= m.snapshot_ts AND e.snapshot_ts = m.snapshot_ts
              AND e.forward_source = 'american' AND e.fit_forward > 0 AND e.expiry_date > DATE(e.snapshot_ts)
            ORDER BY k.snapshot_ts DESC, k.mark_id DESC, e.expiry_date LIMIT 1)"""
SPOT = "COALESCE(l.level, s.spot)"

# The contributed dividends in force at a fit, as carry_queries.carry_mark_in_force.
MARK = """LATERAL (SELECT k.mark_id FROM carry_marks k WHERE k.name_id = m.name_id AND k.snapshot_ts <= m.snapshot_ts
                 ORDER BY k.snapshot_ts DESC, k.mark_id DESC LIMIT 1)"""


def divs_pv(stock: str) -> str:
    """The dividends' value on the fit's day, up to an expiry, at the growth that takes `stock` to the forward. xl_repos
    does this twice, first on the whole stock and then on the stock less the first answer: the workbook gets the same
    forward from the net repo and the dividends to within 0.01%."""
    return f"""LATERAL (SELECT COALESCE(SUM(v.amount * EXP(-LN({F} / {stock}) / DATEDIFF(m.expiry_date, DATE(m.snapshot_ts))
                                                 * DATEDIFF(v.ex_date, DATE(m.snapshot_ts)))), 0) AS pv
                   FROM carry_mark_divs v WHERE v.mark_id = k.mark_id
                     AND v.ex_date > DATE(m.snapshot_ts) AND v.ex_date <= m.expiry_date)"""
