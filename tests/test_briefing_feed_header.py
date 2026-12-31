"""A live briefing card lists the day's events itself, so its header never draws the calendar activity; the weather
alerts and the rain stay."""

from __future__ import annotations

from datetime import timedelta
from types import MappingProxyType

import pytest

from director.activities.model import Activity
from director.ha import EntityData
from director.rules import CardSource
from tests.test_agenda_feed_activities import ALERT, CALENDAR, NOW, SOURCES, frame, kit_with

MORNING = CardSource(id="morning", name="Morning", kind="card",
                     card={"title": "Morning", "layout": "briefing", "briefing": {"temperature_unit": "celsius"}})


@pytest.fixture(autouse=True)
def morning_source(monkeypatch):
    monkeypatch.setitem(SOURCES, "morning", MORNING)


async def test_a_briefing_feed_with_only_a_calendar_activity_shows_no_island(tmp_path) -> None:
    assert await frame(kit_with(tmp_path, CALENDAR), "morning") == await frame(kit_with(tmp_path), "morning")


async def test_a_briefing_feed_keeps_the_weather_alert(tmp_path) -> None:
    both, alone = kit_with(tmp_path, CALENDAR, ALERT), kit_with(tmp_path, ALERT)
    assert await frame(both, "morning") == await frame(alone, "morning")
    assert await frame(alone, "morning") != await frame(kit_with(tmp_path), "morning")


async def test_a_briefing_feed_keeps_the_rain(tmp_path) -> None:
    rain = Activity(id="rain", name="Rain", enabled=True, entity="weather.rain", template={"type": "rain"})
    forecast = [{"datetime": (NOW + timedelta(minutes=m)).isoformat(), "precipitation": 2.0} for m in range(61)]
    kit = kit_with(tmp_path, rain)
    data = EntityData("2.0", MappingProxyType({"forecast": forecast, "resolution_min": 1}))
    wet = kit_with(tmp_path, rain)
    wet.ha._link.entities["weather.rain"] = data  # the kit's fake Home Assistant view

    assert await frame(wet, "morning") != await frame(kit, "morning")


def test_a_briefing_feed_renders_with_the_header_that_hides_the_calendar(tmp_path) -> None:
    kit = kit_with(tmp_path, CALENDAR)
    assert kit._feed_renderer("briefing").header_next_change(NOW) is None
    assert kit._feed_renderer("info").header_next_change(NOW) is not None
