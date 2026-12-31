"""Excel contract: holiday lists that rebuild business_time's session counts, and the interim repo formula."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from vol_fitter.db.excel_contract import VIEWS, ZONE_CCY, calendar_codes, holidays, implied_repo
from vol_fitter.pricing.business_time import WEEKDAY_CALENDAR, ZONE_CALENDARS, sessions_between


def _count_with_holidays(code: str, asof: date, expiry: date) -> int:
    """What the workbook does: weekdays in (asof, expiry] minus listed holidays."""
    days = pd.bdate_range(pd.Timestamp(asof) + pd.Timedelta(days=1), expiry)
    return len(days.difference(holidays(code)))


def test_holidays_rebuild_session_counts():
    asof = date(2026, 12, 4)
    for code in ("XHKG", "XNYS", "XTKS", "XEUR"):
        for expiry in (date(2026, 12, 31), date(2027, 2, 26), date(2028, 6, 30)):
            assert _count_with_holidays(code, asof, expiry) == sessions_between(code, asof, [expiry])[0], code


def test_weekday_calendar_has_no_holidays():
    assert len(holidays(WEEKDAY_CALENDAR)) == 0


def test_christmas_is_a_hong_kong_holiday():
    assert pd.Timestamp("2026-12-25") in holidays("XHKG")


def test_every_zone_has_a_currency_and_calendar():
    assert set(ZONE_CCY) == set(ZONE_CALENDARS)
    assert set(ZONE_CALENDARS.values()) < set(calendar_codes())


def test_implied_repo_reproduces_forward():
    r, S, F, days = 0.04, 100.0, 101.0, 182
    q = implied_repo(r, F, S, days)
    assert np.isclose(S * np.exp((r - q) * days / 365.0), F)


def test_view_set_is_the_contract():
    assert set(VIEWS) == {"xl_fits", "xl_dynamics", "xl_rates", "xl_repos", "xl_divs", "xl_calendars", "xl_holidays"}
