"""A saved event card end to end: settings on disk, the real card kit, player service, feed, scene and remuxer.

Only the edges are fake: Home Assistant, ffmpeg and the clock. Frames are drawn on the calling thread, so a look at the
feed is followed by its frame without waiting.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import timezone
from types import MappingProxyType
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageChops

from director.__main__ import build_card_kit
from director.card.event.choreography import SONG_FADE_S
from director.card.event.feed import EventFeed
from director.card.header.tokens import FRAME, RESERVE
from director.card.render_pool import inline_pool
from director.card.service import CardKit
from director.config import SizeConfig
from director.ha import EntityData
from director.ha_now_playing import HaNowPlaying
from director.remuxer import CARD_READY_SEGMENTS, CardParams, Remuxer
from director.settings import parse_patch, validate
from director.settings_store import SettingsStore
from tests.fakes import FakeClock, FakeSpawn, settle
from tests.test_ha_now_playing import StubArt, StubHa
from tests.test_header_alert import NOW, wire
from tests.test_settings import make_cfg, raw

PLAYER = "media_player.den"
PAUSE_HOLD_S = 60  # as the card promises, not as the code happens to say
SIZE = 272  # small frames: what is on them is the same
ART = (255, 0, 255)  # a colour nothing else on the card comes near, so artwork is easy to find
SONG = {"media_title": "Slow Carousel", "media_artist": "Odd Meridian",
        "entity_picture": f"/api/media_player_proxy/{PLAYER}?token=fake&cache=1"}
PARTY = {"id": None, "name": "Party", "kind": "card", "card": {
    "title": "Robin's birthday", "layout": "event",
    "event": {"type": "birthday", "name": "Robin", "age": 7, "player": {"entity_id": PLAYER}}}}
MUSIC = {"id": None, "name": "Music", "enabled": True, "entity": "now_playing.ha_den",
         "template": {"type": "now_playing"}}
ALERTS = {"id": None, "name": "Alerts", "enabled": True, "entity": "nws.alerts",
          "template": {"type": "alert", "min_severity": "Moderate"}}


class Virtual:
    """An in-process entity source with one entity."""

    def __init__(self, state: str, **attributes: object) -> None:
        self.data = EntityData(state, MappingProxyType(attributes))
        self.listeners: list = []

    def entity(self, entity_id: str) -> EntityData:
        return self.data

    def add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)


@dataclass
class Home:
    kit: CardKit
    ha: StubHa
    clock: FakeClock
    alerts: Virtual
    source_id: str

    async def look(self, feed: EventFeed, seconds: float = 0.0, looks: int = 2) -> Image.Image:
        """The feed's frame `seconds` on, after enough looks for a song to be drawn and swapped in."""
        await self.clock.advance(seconds)
        for _ in range(looks):
            feed.frame_bytes()
            await settle()
        return picture(feed.frame_bytes())


def picture(frame: bytes) -> Image.Image:
    return Image.frombytes("RGB", (SIZE, SIZE), frame)


def shows_artwork(image: Image.Image) -> bool:
    red, green, blue = image.split()
    lit = ImageChops.multiply(red.point(lambda v: 255 * (v > 200)), blue.point(lambda v: 255 * (v > 200)))
    return ImageChops.multiply(lit, green.point(lambda v: 255 * (v < 60))).getbbox() is not None


@pytest.fixture
async def home(tmp_path):
    cfg = make_cfg(crop=False).model_copy(update={"output_size": SizeConfig(w=SIZE, h=SIZE),
                                                  "state_path": str(tmp_path / "state.json")})
    path = tmp_path / "settings.json"
    settings = validate(parse_patch(raw(sources=[PARTY], rules=[], activities=[MUSIC, ALERTS])), cfg, {}, None)
    SettingsStore(path, cfg).save(0, settings)
    store = SettingsStore(path, cfg)  # as after a restart: read back from the file
    clock, ha, art = FakeClock(NOW.astimezone(timezone.utc)), StubHa(), StubArt()
    art.image = Image.new("RGB", (64, 64), ART)
    players = HaNowPlaying(ha, art, clock, lambda: None, lambda: store.current().ha_players())
    players.start()
    alerts = Virtual("0", alerts=[])
    kit = build_card_kit(cfg, ha, clock, store, {}, MagicMock(), "test", now_playing=players,
                         virtual={"now_playing": Virtual("playing", title="Paper Boats"), "nws": alerts})
    kit = replace(kit, event=replace(kit.event, frame_pool=inline_pool))
    yield Home(kit, ha, clock, alerts, store.current().sources[0].id)
    await players.close()


async def test_a_song_appears_survives_a_pause_and_fades_after_a_minute(home: Home) -> None:
    feed = home.kit.feed(home.source_id)
    assert isinstance(feed, EventFeed)
    await feed.start()
    try:
        assert not shows_artwork(await home.look(feed, 4))
        home.ha.set(PLAYER, "playing", **SONG)
        await home.look(feed, 1)
        assert shows_artwork(await home.look(feed, SONG_FADE_S + 1))
        home.ha.set(PLAYER, "paused", **SONG)
        await home.look(feed)
        assert shows_artwork(await home.look(feed, PAUSE_HOLD_S - 1))
        await home.look(feed, 2)
        assert not shows_artwork(await home.look(feed, SONG_FADE_S + 1))
    finally:
        await feed.stop()


async def test_the_header_shows_a_weather_alert_and_never_the_clock_or_another_activity(home: Home) -> None:
    now = home.clock.now()
    assert home.kit.new_renderer().header_key(now).chosen.activity.name == "Music"  # an ordinary card shows it
    feed = home.kit.feed(home.source_id)
    bare = replace(home.kit, event=replace(home.kit.event, headed=lambda inner: inner)).feed(home.source_id)
    await feed.start()
    await bare.start()
    try:
        headed, plain = [await home.look(f, s) for f, s in ((feed, 5), (bare, 0))]
        assert headed.tobytes() == plain.tobytes()
        home.alerts.data = EntityData("1", MappingProxyType({"alerts": [wire()]}))
        await home.look(feed, 1)
        await home.look(bare)
        headed, plain = [await home.look(f, s) for f, s in ((feed, 3), (bare, 0))]
        changed = ImageChops.difference(headed, plain).getbbox()
        assert changed is not None and changed[3] <= RESERVE * SIZE / FRAME + 1  # + 1: rounding at this size
    finally:
        await feed.stop()
        await bare.stop()


async def test_the_encoder_gets_whole_frames_with_the_song_on_them(home: Home, tmp_path) -> None:
    home.ha.set(PLAYER, "playing", **SONG)
    spawn = FakeSpawn()
    remuxer = Remuxer(str(tmp_path / "hls"), "http://homestage.test", spawn=spawn, clock=home.clock,
                      card_feeds=home.kit.feed, card_size=SizeConfig(w=SIZE, h=SIZE), card_fps=1)
    starting = asyncio.create_task(remuxer.start(CardParams(home.source_id)))
    await settle()
    spawn.last.write_segments(CARD_READY_SEGMENTS)
    await home.clock.advance(1)
    await starting
    written = spawn.last.stdin.writes
    try:
        await home.clock.advance(6)
        assert not remuxer.failed.done()
        assert {len(frame) for frame in written} == {SIZE * SIZE * 3}
        assert not shows_artwork(picture(written[0])) and shows_artwork(picture(written[-1]))
    finally:
        await remuxer.stop()


async def test_the_preview_is_a_still_even_without_home_assistant(home: Home) -> None:
    home.ha.set(PLAYER, "playing", **SONG)
    await settle()
    assert shows_artwork(await home.kit.preview(home.source_id))
    home.ha.connected = False
    for listener in tuple(home.ha.listeners):
        listener()
    still = await home.kit.preview(home.source_id)
    assert still.size == (SIZE, SIZE) and not shows_artwork(still)
