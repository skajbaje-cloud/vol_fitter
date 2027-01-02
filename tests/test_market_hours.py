"""Scheduled snap times against the exchange calendars: holidays, half-days, late opens, lunch, and zones without one."""
from __future__ import annotations

from datetime import date, datetime, time

import pytest

from vol_fitter.scheduling import market_hours
from vol_fitter.scheduling.clock import firings_between, local_to_utc, next_firing
from vol_fitter.scheduling.market_hours import closed_reason, open_firings
from vol_fitter.scheduling.models import ScheduleEntry

NY, HK, SEOUL, TOKYO, BERLIN = "America/New_York", "Asia/Hong_Kong", "Asia/Seoul", "Asia/Tokyo", "Europe/Berlin"


def _closed(zone, day, h, m):
    return closed_reason(zone, local_to_utc(day, time(h, m), zone))


@pytest.mark.parametrize("zone, day, h, m, why", [
    (NY, date(2026, 11, 26), 9, 45, "exchange closed all day"),            # Thanksgiving
    (NY, date(2026, 11, 27), 14, 15, "exchange closed at 13:00"),          # the half-day after it
    (HK, date(2026, 12, 31), 14, 15, "exchange closed at 12:00"),
    (HK, date(2027, 1, 5), 12, 15, "exchange on its break, 12:00 to 13:00"),
    (HK, date(2027, 1, 1), 9, 45, "exchange closed all day"),              # the year's first and last days
    (SEOUL, date(2026, 12, 31), 15, 15, "exchange closed all day"),
    (SEOUL, date(2027, 1, 4), 9, 45, "exchange opens at 10:00"),           # Korea's first session opens an hour late
    (TOKYO, date(2027, 1, 11), 9, 15, "exchange closed all day"),
    (BERLIN, date(2026, 12, 24), 11, 15, "exchange closed all day"),
    (NY, date(2027, 1, 9), 10, 15, "exchange closed all day"),             # a Saturday
])
def test_closed(zone, day, h, m, why):
    assert _closed(zone, day, h, m) == why


@pytest.mark.parametrize("zone, day, h, m", [
    (NY, date(2026, 11, 27), 12, 15), (NY, date(2027, 1, 5), 15, 15), (NY, date(2027, 7, 15), 9, 45),
    (HK, date(2026, 12, 31), 10, 15), (HK, date(2027, 1, 5), 14, 15), (SEOUL, date(2027, 1, 5), 9, 45),
    (TOKYO, date(2027, 1, 5), 15, 15), (BERLIN, date(2027, 1, 5), 17, 15),
])
def test_open(zone, day, h, m):
    assert _closed(zone, day, h, m) is None


def test_no_calendar_means_open(monkeypatch):
    assert _closed("America/Sao_Paulo", date(2026, 12, 25), 11, 0) is None      # a zone with none mapped
    assert closed_reason(None, datetime(2026, 12, 25, 15, 0)) is None
    monkeypatch.setattr(market_hours, "_calendar", lambda code, year: None)     # holidays not recorded that far
    assert _closed(NY, date(2029, 12, 25), 10, 15) is None


def test_one_look_up_per_exchange_and_time(monkeypatch):
    asked = []
    real = market_hours._calendar
    monkeypatch.setattr(market_hours, "_calendar", lambda code, year: asked.append(code) or real(code, year))
    at = local_to_utc(date(2028, 3, 7), time(10, 20), HK)
    assert [closed_reason(HK, at) for _ in range(50)] == [None] * 50 and asked == ["XHKG"]


def test_next_firing_passes_over_closed_days():
    e = ScheduleEntry(name_id=1, name="X", timezone=NY, times=(time(9, 45),))
    friday = datetime(2027, 1, 15, 20, 0)
    assert next_firing(e, friday).fire_utc == datetime(2027, 1, 18, 14, 45)                       # Martin Luther King Day
    assert next_firing(e, friday, find=open_firings).fire_utc == datetime(2027, 1, 19, 14, 45)
    assert len(firings_between(e, friday, datetime(2027, 1, 23))) == len(open_firings(e, friday, datetime(2027, 1, 23))) + 1
