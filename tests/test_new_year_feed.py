"""A saved New Year card through the real card kit and feed: fake clock, Home Assistant and scene.

Frames are drawn on the calling thread, so a look at the feed is followed by its frame without waiting.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from director.__main__ import build_card_kit
from director.card.event import still as still_module
from director.card.event.feed import EventFeed
from director.card.render_pool import inline_pool
from director.card.service import CardKit
from director.config import SizeConfig
from director.ha import EntityData
from director.settings import parse_patch, validate
from director.settings_store import SettingsStore
from tests import fakes
from tests.fakes import FakeClock, settle
from tests.test_ha_now_playing import StubHa
from tests.test_header_alert import wire
from tests.test_settings import make_cfg, raw

ENTITY = "input_boolean.new_year_celebration"
SIZE = 272
TICK = 1 / 15
ALERTS = {"id": None, "name": "Alerts", "enabled": True, "entity": "nws.alerts",
          "template": {"type": "alert", "min_severity": "Moderate"}}


def new_year_source(delay: float = 5, entity: str | None = ENTITY) -> dict:
    return {"id": None, "name": "New Year", "kind": "card", "clock": False, "card": {
        "title": "New Year", "layout": "event",
        "event": {"type": "new_year", "entity": entity, "playback_delay_s": delay}}}


class Scenes:
    """Stands in for the scene class: notes what is drawn, and returns frames that differ by moment."""

    def __init__(self) -> None:
        self.made: list[int] = []
        self.drawn: list[tuple[float, float]] = []
        self.fail_at: int | None = None

    def __call__(self, year: int, size: int) -> "Scenes":
        self.made.append(year)
        self.size = size
        return self

    def frame(self, t: float, until: float = math.inf) -> Image.Image:
        if self.fail_at == len(self.drawn):
            self.fail_at = None
            raise RuntimeError("a frame that cannot be drawn")
        self.drawn.append((t, until))
        n = len(self.drawn)
        return Image.new("RGB", (self.size, self.size), (n % 256, n // 256 % 256, 7))

    def still(self) -> Image.Image:
        return Image.new("RGB", (self.size, self.size), "teal")

    @property
    def times(self) -> list[float]:
        return [t for t, _ in self.drawn]


class Alerts:
    def __init__(self) -> None:
        self.data = EntityData("0", MappingProxyType({"alerts": []}))

    def entity(self, entity_id: str) -> EntityData:
        return self.data

    def add_listener(self, listener):
        return lambda: None


@dataclass
class Home:
    kit: CardKit
    ha: StubHa
    clock: FakeClock
    store: SettingsStore
    scenes: Scenes
    alerts: Alerts
    cfg: object
    midnight: datetime

    @property
    def source_id(self) -> str:
        return self.store.current().sources[0].id

    def seen(self) -> float:
        """Seconds from midnight as the picture drawn now is seen."""
        return (self.clock.now() - self.midnight).total_seconds() + 5

    async def play(self, feed: EventFeed, seconds: float, every: float = TICK) -> bytes:
        """`seconds` of looks, one a frame; a long dull stretch takes fewer."""
        for _ in range(round(seconds / every)):
            await self.clock.advance(every)
            frame = feed.frame_bytes()
            await settle()
        return frame

    def set_delay(self, delay: float) -> None:
        source = {**new_year_source(delay), "id": self.source_id}
        current = self.store.current()
        patch = validate(parse_patch(raw(sources=[source], rules=[], activities=[])), self.cfg, {}, current)
        self.store.save(self.store.version, patch)


@pytest.fixture
async def make_home(tmp_path, monkeypatch):
    scenes, feeds = Scenes(), []
    monkeypatch.setattr(still_module, "NewYearScene", scenes)
    monkeypatch.setattr(still_module, "_STILLS", {})
    monkeypatch.setattr(fakes, "SETTLE_ROUNDS", 8)  # a frame drawn inline needs a few turns; many looks add up

    def make(before_midnight: float = 17.0, entity: str | None = ENTITY) -> tuple[Home, EventFeed]:
        cfg = make_cfg(crop=False).model_copy(update={"output_size": SizeConfig(w=SIZE, h=SIZE),
                                                      "state_path": str(tmp_path / "state.json")})
        path = tmp_path / "settings.json"
        settings = validate(parse_patch(raw(sources=[new_year_source(entity=entity)], rules=[],
                                            activities=[ALERTS])), cfg, {}, None)
        SettingsStore(path, cfg).save(0, settings)
        store = SettingsStore(path, cfg)
        midnight = datetime(2027, 1, 1, tzinfo=cfg.location.zone).astimezone(timezone.utc)
        clock, ha, alerts = FakeClock(midnight - timedelta(seconds=before_midnight)), StubHa(), Alerts()
        kit = build_card_kit(cfg, ha, clock, store, {}, MagicMock(), "test", virtual={"nws": alerts})
        kit = replace(kit, event=replace(kit.event, frame_pool=inline_pool))
        home = Home(kit, ha, clock, store, scenes, alerts, cfg, midnight)
        feed = kit.feed(home.source_id)
        feeds.append(feed)
        return home, feed

    yield make
    for feed in feeds:
        await feed.stop()


def even(times: list[float]) -> bool:
    return all(0 < b - a < 2 * TICK for a, b in zip(times, times[1:]))


async def test_it_counts_down_through_midnight_and_calms_after_a_minute(make_home) -> None:
    home, feed = make_home()
    await feed.start()
    await home.play(feed, 16)  # through midnight a frame at a time
    assert home.scenes.times[0] == pytest.approx(-12) and even(home.scenes.times)
    await home.play(feed, 61, every=0.5)
    times = home.scenes.times
    assert home.scenes.made == [2027]
    assert times[-1] == pytest.approx(65, abs=3 * TICK)
    assert all(a <= b for a, b in zip(times, times[1:]))
    assert {until for _, until in home.scenes.drawn} == {60}


async def test_the_entity_takes_the_show_on_and_off(make_home) -> None:
    home, feed = make_home()
    await feed.start()
    await home.play(feed, 17)
    home.ha.set(ENTITY, "on")  # at real midnight, five seconds into the show as seen
    await home.play(feed, 5)
    assert even(home.scenes.times)
    await home.play(feed, 65, every=0.5)
    assert home.scenes.drawn[-1] == (pytest.approx(75, abs=3 * TICK), math.inf)
    home.ha.set(ENTITY, "off")
    await home.play(feed, 2)
    t, until = home.scenes.drawn[-1]
    assert until == pytest.approx(75, abs=3 * TICK) and t > until


@pytest.mark.parametrize("trouble", ["disconnected", "unavailable", "missing"])
async def test_trouble_with_home_assistant_leaves_the_show_running(make_home, trouble: str) -> None:
    home, feed = make_home()
    home.ha.set(ENTITY, "on")
    await feed.start()
    await home.play(feed, 30, every=0.5)
    if trouble == "disconnected":
        home.ha.connected = False
    elif trouble == "unavailable":
        home.ha.set(ENTITY, "unavailable")
    else:
        del home.ha.data[ENTITY]
    await home.play(feed, 60, every=0.5)
    assert home.scenes.drawn[-1] == (pytest.approx(home.seen(), abs=3 * TICK), math.inf)


async def test_a_card_without_an_entity_runs_by_clock(make_home) -> None:
    home, feed = make_home(entity=None)
    home.ha.set(ENTITY, "on")
    await feed.start()
    await home.play(feed, 1)
    assert home.scenes.drawn[-1] == (pytest.approx(home.seen(), abs=2 * TICK), 60)


async def test_the_delay_is_read_as_it_is_saved_without_a_new_feed(make_home) -> None:
    home, feed = make_home(before_midnight=60)
    await feed.start()
    await home.play(feed, 1)
    home.set_delay(9)
    await home.play(feed, 1)
    assert home.scenes.times[-1] == pytest.approx(home.seen() + 4, abs=2 * TICK)
    assert home.scenes.made == [2027]


async def test_a_removed_source_keeps_the_delay_it_had(make_home) -> None:
    home, feed = make_home(before_midnight=60)
    await feed.start()
    current = home.store.current()
    empty = validate(parse_patch(raw(sources=[], rules=[], activities=[])), home.cfg, {}, current)
    home.store.save(home.store.version, empty)
    for _ in range(15):
        await home.clock.advance(TICK)
        feed.frame_bytes()
        await settle()
    assert home.scenes.times[-1] == pytest.approx((home.clock.now() - home.midnight).total_seconds() + 5,
                                                  abs=2 * TICK)


async def test_the_header_is_left_off_even_in_a_weather_alert(make_home) -> None:
    home, feed = make_home()
    home.alerts.data = EntityData("1", MappingProxyType({"alerts": [wire()]}))
    await feed.start()
    frame = await home.play(feed, 3)
    colours = Image.frombytes("RGB", (SIZE, SIZE), frame).getcolors()
    assert colours is not None and len(colours) == 1  # the scene's flat frame, untouched


async def test_a_failing_entity_read_or_time_zone_never_reaches_the_encoder(make_home, caplog) -> None:
    home, feed = make_home(before_midnight=60)
    broken = {"on": False}

    def state(entity_id: str) -> str | None:
        if broken["on"]:
            raise RuntimeError("no state")
        return None

    def zone() -> ZoneInfo:
        if broken["on"]:
            raise RuntimeError("no zone")
        return home.cfg.location.zone

    kit = replace(home.kit, event=replace(home.kit.event, state=state, zone=zone))
    feed = kit.feed(home.source_id)
    await feed.start()
    try:
        await home.play(feed, 1)
        broken["on"] = True
        with caplog.at_level(logging.WARNING):
            await home.play(feed, 2)
        assert even(home.scenes.times)
        assert home.scenes.times[-1] == pytest.approx(home.seen(), abs=2 * TICK)
    finally:
        await feed.stop()
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1  # once a minute at most


async def test_the_homes_time_zone_changing_is_followed(make_home) -> None:
    home, _ = make_home(before_midnight=60)
    zone = {"now": home.cfg.location.zone}
    kit = replace(home.kit, event=replace(home.kit.event, zone=lambda: zone["now"]))
    feed = kit.feed(home.source_id)
    await feed.start()
    try:
        await home.play(feed, 1)
        ahead = datetime(2027, 1, 1, tzinfo=home.cfg.location.zone)
        zone["now"] = ZoneInfo("Pacific/Kiritimati")
        behind = (ahead - datetime(2027, 1, 1, tzinfo=zone["now"])).total_seconds()
        await home.play(feed, 1)
        assert home.scenes.times[-1] == pytest.approx(home.seen() + behind, abs=2 * TICK)
    finally:
        await feed.stop()


async def test_a_frame_that_cannot_be_drawn_is_repeated_and_the_show_goes_on(make_home) -> None:
    home, feed = make_home()
    await feed.start()
    await home.play(feed, 1)
    home.scenes.fail_at = len(home.scenes.drawn)
    before = feed.frame_bytes()
    await settle()
    assert feed.frame_bytes() == before
    await settle()
    assert await home.play(feed, 1) != before
