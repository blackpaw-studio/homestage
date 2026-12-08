"""Golden-hour window computation."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from director.config import LocationConfig, WindowConfig
from director.scheduler import Scheduler

NY = ZoneInfo("America/New_York")
LOCATION = LocationConfig(lat=41.2, lon=-74.0, tz="America/New_York")
WINDOW = WindowConfig(before_min=45, after_min=15)

# astral and NOAA model atmospheric refraction slightly differently.
SUNSET_TOLERANCE_MIN = 2

# NOAA solar calculator equations (Meeus), 41.2 N 74.0 W, 2026 (local time).
NOAA_SUNSETS = {
    date(2026, 6, 21): datetime(2026, 6, 21, 20, 32, tzinfo=NY),
    date(2026, 12, 21): datetime(2026, 12, 21, 16, 30, tzinfo=NY),
}


@pytest.fixture
def scheduler() -> Scheduler:
    return Scheduler(LOCATION, WINDOW)


@pytest.mark.parametrize(
    "day", [date(2026, 3, 8), date(2026, 11, 1), date(2026, 6, 21), date(2026, 12, 21)]
)
def test_window_lasts_exactly_before_plus_after(scheduler, day):
    window = scheduler.window_for(day)
    assert window.end - window.start == timedelta(minutes=60)


@pytest.mark.parametrize("day", [date(2026, 3, 8), date(2026, 11, 1)])
def test_window_is_local_new_york_time_on_dst_days(scheduler, day):
    window = scheduler.window_for(day)
    assert window.start.tzinfo is not None
    assert window.start.astimezone(NY).date() == day
    # Golden hour is late afternoon/evening local time, never shifted by an hour.
    assert 16 <= window.start.astimezone(NY).hour <= 19


@pytest.mark.parametrize("day, noaa", NOAA_SUNSETS.items())
def test_sunset_matches_noaa(scheduler, day, noaa):
    window = scheduler.window_for(day)
    sunset = window.start + timedelta(minutes=45)
    assert abs((sunset - noaa).total_seconds()) <= SUNSET_TOLERANCE_MIN * 60


def test_active_or_next_returns_today_before_end(scheduler):
    today = scheduler.window_for(date(2026, 6, 21))
    for now in (datetime(2026, 6, 21, 9, 0, tzinfo=NY), today.start, today.end - timedelta(seconds=1)):
        assert scheduler.active_or_next(now) == today


def test_active_or_next_returns_tomorrow_at_or_after_end(scheduler):
    today = scheduler.window_for(date(2026, 6, 21))
    tomorrow = scheduler.window_for(date(2026, 6, 22))
    assert scheduler.active_or_next(today.end) == tomorrow
    assert scheduler.active_or_next(datetime(2026, 6, 21, 23, 59, tzinfo=NY)) == tomorrow


def test_active_or_next_accepts_utc_now(scheduler):
    today = scheduler.window_for(date(2026, 6, 21))
    utc_now = datetime(2026, 6, 21, 12, 0, tzinfo=ZoneInfo("UTC"))
    assert scheduler.active_or_next(utc_now) == today


def test_window_contains(scheduler):
    window = scheduler.window_for(date(2026, 6, 21))
    assert window.contains(window.start)
    assert not window.contains(window.end)


def test_next_start_after_is_strictly_later(scheduler):
    today = scheduler.window_for(date(2026, 6, 21))
    tomorrow = scheduler.window_for(date(2026, 6, 22))
    assert scheduler.next_start_after(today.start - timedelta(seconds=1)) == today.start
    assert scheduler.next_start_after(today.start) == tomorrow.start
    assert scheduler.next_start_after(today.start + timedelta(minutes=10)) == tomorrow.start


def test_sunset_for_is_the_window_anchor(scheduler):
    day = date(2026, 6, 21)
    sun = scheduler.sunset_for(day)
    window = scheduler.window_for(day)
    assert sun.tzinfo is not None and sun.utcoffset() == timedelta(hours=-4)
    assert window.start == sun - timedelta(minutes=45) and window.end == sun + timedelta(minutes=15)
