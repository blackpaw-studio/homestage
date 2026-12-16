"""The shared header on the real feeds: the clock rides every frame, follows the minute, and touches nothing below it."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image, ImageChops

from director.card.feed import CardFeed, FeedDeps
from director.card.header.tokens import RESERVE
from director.card.np_feed import NowPlayingFeed, NpFeedDeps
from director.card.np_render import NowPlayingRenderer
from director.card.render import CardRenderer
from director.card.service import with_header
from director.rules import CardSource
from tests.card_scenes import D_COURIER, SCENES, TILES, TZ, FakeHaView
from tests.fakes import FakeClock, settle
from tests.test_np_feed import PLAYING, FakeLive

SIZE = 544  # the header scales with the frame; half size keeps the real renders cheap
START = datetime(2026, 12, 7, 2, 14, 45, tzinfo=timezone.utc)  # 9:14:45 PM in New York: the minute turns in 15 s


class ListenableHa(FakeHaView):
    def add_listener(self, listener):
        return lambda: None


def frame_of(feed) -> Image.Image:
    return Image.frombytes("RGB", (SIZE, SIZE), feed.frame_bytes())


def band(image: Image.Image) -> Image.Image:
    return image.crop((0, 0, SIZE, round(RESERVE * SIZE / 1088)))


def body(image: Image.Image) -> Image.Image:
    return image.crop((0, round(RESERVE * SIZE / 1088), SIZE, SIZE))


async def test_a_card_feed_paints_the_clock_and_repaints_it_when_the_minute_turns() -> None:
    scene = SCENES["nomap-many"]
    clock = FakeClock(START)
    deps = FeedDeps(renderer=with_header(CardRenderer(SIZE, TZ), TZ), ha=ListenableHa(entities=scene.ha.entities),
                    images=None, tiles=None, clock=clock, map_tiles=TILES, api_key=None)
    feed = CardFeed(CardSource(id="laundry", name="Laundry", kind="card", card=scene.card), deps)
    await feed.start()
    try:
        before = frame_of(feed)
        assert band(before).convert("L").getextrema()[1] > 200  # the clock's glyphs, in the header band
        await clock.advance(16)
        await settle()
        after = frame_of(feed)
        assert ImageChops.difference(band(before), band(after)).getbbox() is not None  # 9:14 → 9:15
        assert ImageChops.difference(body(before), body(after)).getbbox() is None  # nothing else moved
    finally:
        await feed.stop()


async def test_a_now_playing_feed_paints_the_clock_and_repaints_it_when_the_minute_turns() -> None:
    clock, live = FakeClock(START), FakeLive()
    live.states["den"] = PLAYING
    deps = NpFeedDeps(renderer=with_header(NowPlayingRenderer(SIZE, TZ), TZ), live=live, clock=clock)
    feed = NowPlayingFeed("den", deps)
    await feed.start()
    try:
        before = frame_of(feed)
        assert band(before).convert("L").getextrema()[1] > 200
        await clock.advance(16)
        await settle()
        after = frame_of(feed)
        assert ImageChops.difference(band(before), band(after)).getbbox() is not None
    finally:
        await feed.stop()


def test_the_header_changes_nothing_below_its_band_and_the_delivery_motion_survives_it() -> None:
    scene = SCENES["delivery-near"]
    inner, headered = CardRenderer(SIZE, TZ), with_header(CardRenderer(SIZE, TZ), TZ)
    kw = dict(image=None, tile=lambda z, x, y: None, map_tiles=scene.map_tiles, api_key=None)
    now = scene.now
    plain_motion = headered_motion = None
    for step in range(3):  # the camera eases from frame to frame: the motion has to come back round
        at = now + timedelta(seconds=step)
        plain = inner.render(scene.card, scene.ha, at, motion=plain_motion, **kw)
        wrapped = headered.render(scene.card, scene.ha, at, motion=headered_motion, **kw)
        plain_motion, headered_motion = plain.motion, wrapped.motion
        assert ImageChops.difference(body(plain.image), body(wrapped.image)).getbbox() is None, step
        assert wrapped.animating == plain.animating and wrapped.motion[0] == plain.motion


def test_the_stream_overlay_panel_takes_the_header_too() -> None:
    from director.card.panel_render import PanelCardRenderer
    from tests.card_scenes import PANEL_CARD, PANEL_SCENES

    scene = PANEL_SCENES["panel-bright"]
    result = with_header(PanelCardRenderer(TZ), TZ).render(PANEL_CARD, scene.ha, START)
    assert result.image.mode == "RGBA"
    top = result.image.crop((0, 0, 1088, RESERVE)).getchannel("A")
    plain = PanelCardRenderer(TZ).render(PANEL_CARD, scene.ha, START).image.crop((0, 0, 1088, RESERVE)).getchannel("A")
    assert ImageChops.difference(top, plain).getbbox() is not None  # the clock is on the overlay


def test_the_production_card_kit_puts_the_header_on_every_renderer(tmp_path) -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from director.__main__ import build_card_kit
    from director.card.header.renderer import HeaderedRenderer, LiveRenderer

    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None, state_path=str(tmp_path / "state.json"),
                          map_tiles=None,
                          logo_hosts=("a.espncdn.com",))
    kit = build_card_kit(cfg, MagicMock(), FakeClock(START), MagicMock(), {}, MagicMock(), "test",
                         now_playing=FakeLive())
    assert kit.now_playing is not None
    assert kit.new_renderer is not None and kit.new_panel_renderer is not None
    for renderer in (kit.renderer, kit.panel_renderer, kit.now_playing.renderer(), kit.now_playing.preview,
                     kit.new_renderer(), kit.new_panel_renderer()):
        assert isinstance(renderer, (HeaderedRenderer, LiveRenderer))  # the previews are live: they follow the zone
    assert kit.new_renderer() is not kit.new_renderer()  # one per feed


def test_previews_and_replays_draw_no_island_but_feeds_do(tmp_path) -> None:
    """A replayed or previewed frame is not "now": it must not show the live activity or touch the shared reason log."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from director.__main__ import build_card_kit

    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None, state_path=str(tmp_path / "state.json"),
                          map_tiles=None,
                          logo_hosts=("a.espncdn.com",))
    kit = build_card_kit(cfg, MagicMock(), FakeClock(START), MagicMock(), {}, MagicMock(), "test",
                         now_playing=FakeLive())
    assert kit.board is not None and kit.now_playing is not None
    for preview in (kit.renderer, kit.panel_renderer, kit.now_playing.preview):
        assert preview.header_key(START) is None  # a clock-only header: it never reads the board
    kit.board.select = MagicMock(side_effect=AssertionError("a preview read the live board"))  # type: ignore[method-assign]
    for preview in (kit.renderer, kit.now_playing.preview):
        preview.header_key(START)
    feeds = (kit.new_renderer(), kit.new_panel_renderer(), kit.now_playing.renderer(), kit.new_header_renderer())
    for feed_renderer in feeds:
        with pytest.raises(AssertionError):
            feed_renderer.header_key(START)  # feeds read the board


def test_the_now_playing_idle_face_gets_no_header_clock() -> None:
    from dataclasses import replace

    idle = replace(PLAYING, status="connecting", play_state="unknown")
    bare = NowPlayingRenderer(SIZE, TZ).render(idle, START, artwork=None, device="Den")
    headered = with_header(NowPlayingRenderer(SIZE, TZ), TZ).render(idle, START, artwork=None, device="Den")
    assert not isinstance(bare.content, type(None)) and bare.content.line  # the idle face: its own 322 px clock
    assert headered.image.tobytes() == bare.image.tobytes()  # so the header adds nothing, band included
    media = with_header(NowPlayingRenderer(SIZE, TZ), TZ).render(PLAYING, START, artwork=None, device="Den")
    plain = NowPlayingRenderer(SIZE, TZ).render(PLAYING, START, artwork=None, device="Den")
    assert ImageChops.difference(band(media.image), band(plain.image)).getbbox() is not None  # while media does


def test_the_now_playing_scene_never_shows_the_now_playing_island_while_other_feeds_and_activities_do(tmp_path) -> None:
    """The scene already says what is playing; the other feeds (a camera's overlay, a card) carry the island, and
    every other activity still draws on the scene."""
    from types import MappingProxyType, SimpleNamespace
    from unittest.mock import MagicMock

    from director.__main__ import build_card_kit
    from director.activities.model import Activity
    from director.card.header.source import HeaderKey
    from director.ha import EntityData
    from director.settings import EffectiveSettings, RetryConfig

    class Players:
        def entity(self, entity_id):
            return EntityData("playing", MappingProxyType({"title": "Blue in Green"}))

        def add_listener(self, listener):
            return lambda: None

    class Ha(Players):
        def entity(self, entity_id):
            return EntityData("open", MappingProxyType({}))

    playing = Activity(id="np", name="Now playing", enabled=True, entity="now_playing.atv_den",
                       template={"type": "now_playing"})
    garage = Activity(id="garage", name="Garage", enabled=True, entity="cover.garage",
                      template={"type": "text", "title": "Garage open"})
    cfg = SimpleNamespace(location=SimpleNamespace(zone=TZ, tz=TZ.key), output_size=None,
                          state_path=str(tmp_path / "state.json"), map_tiles=None, logo_hosts=())

    def chosen(activities, which):
        settings = MagicMock()
        settings.current.return_value = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=(), rules=(),
                                                          activities=activities)
        kit = build_card_kit(cfg, Ha(), FakeClock(START), settings, {}, MagicMock(), "test", now_playing=FakeLive(),
                             virtual={"now_playing": Players()})
        renderer = kit.now_playing.renderer() if which == "np" else kit.new_header_renderer()
        key = renderer.header_key(START)
        assert isinstance(key, HeaderKey)
        return getattr(key.chosen, "activity", None) and key.chosen.activity.id

    assert chosen((playing,), "camera") == "np"
    assert chosen((playing,), "np") is None
    assert chosen((playing, garage), "np") == "garage"
