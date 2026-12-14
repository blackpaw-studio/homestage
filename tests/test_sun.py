"""Sun provider: astral behind a small protocol; polar days give None, never an exception."""

from datetime import date, timedelta

import pytest

from director.config import LocationConfig, WindowConfig
from director.scheduler import Scheduler
from director.sun import AstralSun

NYC = LocationConfig(lat=41.2, lon=-74.0, tz="America/New_York")
SVALBARD = LocationConfig(lat=78.22, lon=15.65, tz="Arctic/Longyearbyen")
DAYS = [date(2026, 3, 8), date(2026, 6, 21), date(2026, 12, 5)]


@pytest.mark.parametrize("day", DAYS)
def test_sunset_matches_the_v1_scheduler(day):
    assert AstralSun(lambda: NYC).sunset(day) == Scheduler(NYC, WindowConfig()).sunset_for(day)


@pytest.mark.parametrize("day", DAYS)
def test_golden_hours_bracket_sunrise_and_sunset(day):
    sun = AstralSun(lambda: NYC)
    m_start, m_end = sun.golden_hour(day, rising=True)
    e_start, e_end = sun.golden_hour(day, rising=False)
    assert m_start < sun.sunrise(day) < m_end
    assert e_start < sun.sunset(day) < e_end
    assert timedelta(minutes=20) < e_end - e_start < timedelta(hours=3)


def test_polar_day_returns_none():
    sun = AstralSun(lambda: SVALBARD)
    midsummer = date(2026, 6, 21)
    assert sun.sunset(midsummer) is None and sun.sunrise(midsummer) is None
    assert sun.golden_hour(midsummer, rising=False) is None


@pytest.mark.parametrize("day", DAYS)
def test_migrated_sun_rule_window_equals_the_v1_window(day):
    from director.evaluator import trigger_window
    from director.rules import SunTrigger

    trigger = SunTrigger(type="sun", event="sunset", start_offset_min=-180, end_offset_min=180)
    v1 = Scheduler(NYC, WindowConfig(before_min=180, after_min=180)).window_for(day)
    window = trigger_window(trigger, day, AstralSun(lambda: NYC), NYC.zone)
    assert (window.start, window.end) == (v1.start, v1.end)


def test_the_sun_follows_the_live_location():
    here = {"loc": NYC}
    sun = AstralSun(lambda: here["loc"])
    day = DAYS[2]
    before = sun.sunset(day)
    here["loc"] = LocationConfig(lat=41.2, lon=-104.0, tz="America/Denver")
    after = sun.sunset(day)
    assert after == AstralSun(lambda: here["loc"]).sunset(day)
    assert before.tzinfo.key == "America/New_York" and after.tzinfo.key == "America/Denver"
    assert after != before
