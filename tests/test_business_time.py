"""Business-day time to expiry on exchange holiday calendars."""
from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from vol_fitter.pricing.business_time import (
    WEEKDAY_CALENDAR, calendar_code, sessions_between, sessions_per_year, trading_sessions, year_fraction,
)
from vol_fitter.snapshot.expiry_filter import nth_last_session

NY, HK = "America/New_York", "Asia/Hong_Kong"


def test_weekend_counts_nothing():
    # Fri -> Mon is one session (the Monday)
    assert sessions_between("XNYS", date(2026, 11, 20), ["2026-11-23"]).tolist() == [1]


def test_holiday_is_skipped():
    # Wed -> Fri over US Thanksgiving (Thu 2026-11-26): only Friday counts
    assert sessions_between("XNYS", date(2026, 11, 25), ["2026-11-27"]).tolist() == [1]


def test_hong_kong_and_new_york_holidays_differ():
    # Lunar New Year 2028 closes HK Wed-Fri Jan 26-28; NY trades all three
    asof, expiry = date(2028, 1, 25), ["2028-01-31"]
    assert sessions_between("XHKG", asof, expiry).tolist() == [1]
    assert sessions_between("XNYS", asof, expiry).tolist() == [4]


def test_expiry_day_floored_at_one_session():
    t = year_fraction(date(2026, 11, 20), ["2026-11-20"], NY)
    assert t[0] == pytest.approx(1 / sessions_per_year("XNYS"))


def test_per_market_year_length():
    assert 250 < sessions_per_year("XNYS") < 253
    assert 244 < sessions_per_year("XHKG") < 249
    assert sessions_per_year(WEEKDAY_CALENDAR) == pytest.approx(260.9, abs=0.2)


def test_one_year_out_is_about_one_business_year():
    t = year_fraction(date(2026, 11, 19), ["2027-11-19"], HK)[0]
    assert t == pytest.approx(1.0, abs=0.02)


def test_past_calendar_end_counts_weekdays():
    last = trading_sessions("XNYS")[-1]
    n_last = sessions_between("XNYS", date(2026, 11, 19), [str(last)])[0]
    # one more week beyond the last recorded session adds exactly five weekdays
    beyond = sessions_between("XNYS", date(2026, 11, 19), [str(last + np.timedelta64(7, "D"))])[0]
    assert beyond - n_last == 5


def test_unknown_zone_falls_back_to_weekdays():
    assert calendar_code("Mars/Olympus") == WEEKDAY_CALENDAR
    assert calendar_code(None) == WEEKDAY_CALENDAR


def test_hong_kong_monthly_uses_holidays():
    # Lunar New Year 2028 closes HK Jan 26-28, so the 2nd-last session is the 25th, not the 28th
    assert nth_last_session(2028, 1, 2, HK) == date(2028, 1, 25)
