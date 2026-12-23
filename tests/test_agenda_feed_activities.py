"""A live agenda card says what is next itself, so its header never draws the calendar activity."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType, SimpleNamespace
from unittest.mock import MagicMock

from director.__main__ import build_card_kit
from director.activities.model import Activity
from director.agenda.events import Event, to_attr
from director.ha import EntityData
from director.rules import CardSource
from director.config import SizeConfig
from tests.card_scenes import TILES, TZ, FakeHaView
from tests.fakes import FakeClock

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
SIZE = 544  # half size keeps the real renders cheap

DENTIST = Event("Dentist", NOW + timedelta(minutes=10), NOW + timedelta(minutes=55), False)
AGENDA = EntityData("1", MappingProxyType({"events": [to_attr(DENTIST)]}))
ALERTS = EntityData("1", MappingProxyType({"alerts": [
    {"id": "w", "event": "Wind Advisory", "severity": "Moderate", "headline": None, "onset": None, "ends": None}]}))

CALENDAR = Activity(id="next-up", name="Next up", enabled=True, entity="agenda.today",
                    template={"type": "calendar"})
ALERT = Activity(id="weather", name="Weather", enabled=True, entity="nws.alerts", template={"type": "alert"})
GARAGE = Activity(id="garage", name="Garage", enabled=True, entity="cover.garage",
                  template={"type": "text", "title": "Garage"})
DOOR = Activity(id="door", name="Door", enabled=True, entity="lock.door",
                template={"type": "text", "title": "Door", "symbol": "garage"})

SOURCES = {
    "day": CardSource(id="day", name="Day", kind="card", card={"title": "Today", "layout": "agenda"}),
    "info": CardSource(id="info", name="Info", kind="card",
                       card={"title": "Info", "layout": "info", "fields": [{"entity_id": "cover.garage", "label": "Garage"}]}),
}


class ListenableHa(FakeHaView):
    def add_listener(self, listener):
        return lambda: None


def kit_with(tmp_path, *activities: Activity):
    current = SimpleNamespace(activities=activities, compact_rotate_s=15, map_tiles=TILES, source=SOURCES.get)
    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=SizeConfig(w=SIZE, h=SIZE),
                          state_path=str(tmp_path / "state.json"), map_tiles=None, logo_hosts=())
    text = {e: EntityData("open", MappingProxyType({})) for e in ("cover.garage", "lock.door")}
    return build_card_kit(cfg, ListenableHa(entities=text), FakeClock(NOW),
                          SimpleNamespace(current=lambda: current), {}, MagicMock(), "test",
                          virtual={"agenda": ListenableHa(entities={"agenda.today": AGENDA}),
                                   "nws": ListenableHa(entities={"nws.alerts": ALERTS})})


async def frame(kit, source_id: str) -> bytes:
    feed = kit.feed(source_id)
    await feed.start()
    try:
        return feed.frame_bytes()
    finally:
        await feed.stop()


async def test_an_agenda_feed_with_only_a_calendar_activity_shows_no_island(tmp_path) -> None:
    assert await frame(kit_with(tmp_path, CALENDAR), "day") == await frame(kit_with(tmp_path), "day")


async def test_an_agenda_feed_gives_the_calendar_activitys_slot_to_the_next_one(tmp_path) -> None:
    both, alone = kit_with(tmp_path, CALENDAR, ALERT), kit_with(tmp_path, ALERT)
    assert await frame(both, "day") == await frame(alone, "day")
    assert await frame(alone, "day") != await frame(kit_with(tmp_path), "day")


async def test_another_card_still_shows_the_calendar_activity(tmp_path) -> None:
    assert await frame(kit_with(tmp_path, CALENDAR), "info") != await frame(kit_with(tmp_path), "info")


async def test_an_agenda_feed_leaves_the_other_feeds_compact_where_it_was(tmp_path) -> None:
    kit = kit_with(tmp_path, CALENDAR, GARAGE, DOOR)
    before = await frame(kit, "info")  # calendar primary, the garage beside it
    await frame(kit, "day")  # garage primary there, so only the door is left for its compact
    assert await frame(kit, "info") == before


def test_an_agenda_renderer_is_not_woken_for_the_hidden_calendar_activity(tmp_path) -> None:
    kit = kit_with(tmp_path, CALENDAR)
    assert kit.new_agenda_renderer().header_next_change(NOW) is None
    assert kit.new_renderer().header_next_change(NOW) is not None
