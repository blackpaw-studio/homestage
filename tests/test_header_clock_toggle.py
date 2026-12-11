"""A source's `clock` setting reaches its feeds and previews: off leaves no ink in the clock slot."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from PIL import Image, ImageChops

from director.card.header.tokens import RESERVE
from director.card.np_render import NowPlayingRenderer
from director.card.panel_render import PanelCardRenderer
from director.card.render import CardRenderer
from director.card.service import CardKit, NowPlayingKit, with_header
from director.config import RetryConfig
from director.now_playing_state import NpState
from director.rules import CardSource, NowPlaying, NowPlayingSource, StreamOverlay, StreamSource
from director.settings import EffectiveSettings
from tests.card_scenes import DELIVERY, DELIVERY_ENTITIES, PANEL_CARD, PRINT_ENTITIES, TZ, FakeHaView
from tests.fakes import FakeClock

SIZE = 96
T0 = datetime(2026, 12, 6, 0, 30, tzinfo=timezone.utc)


class Ha(FakeHaView):
    def add_listener(self, listener):
        return lambda: None


class Live:
    def state(self, device_id):
        return NpState(status="connected", play_state="paused", app_name="TV", title="Show")

    def artwork(self, device_id):
        return None

    def name(self, device_id):
        return "Den"

    def add_listener(self, listener):
        return lambda: None


def sources(clock: bool):
    return (
        CardSource(id="card", name="Card", kind="card", card=DELIVERY, clock=clock),
        NowPlayingSource(id="tv", name="TV", kind="now_playing", now_playing=NowPlaying(device_id="den"), clock=clock),
        StreamSource(id="printer", name="Printer", camera_entity="camera.printer", clock=clock,
                     overlay=StreamOverlay(card=PANEL_CARD)),
    )


def kit(clock: bool) -> CardKit:
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=sources(clock), rules=())
    return CardKit(
        renderer=with_header(CardRenderer(SIZE, TZ), TZ), ha=Ha(entities={**DELIVERY_ENTITIES, **PRINT_ENTITIES}),
        images=None, tiles=None, clock=FakeClock(T0), settings=lambda: settings, key_env=None, environ={},
        panel_renderer=with_header(PanelCardRenderer(TZ), TZ),
        new_renderer=lambda: with_header(CardRenderer(SIZE, TZ), TZ),
        new_panel_renderer=lambda: with_header(PanelCardRenderer(TZ), TZ),
        now_playing=NowPlayingKit(live=Live(), renderer=lambda: with_header(NowPlayingRenderer(SIZE, TZ), TZ),
                                  preview=with_header(NowPlayingRenderer(SIZE, TZ), TZ)))


def band(image: Image.Image) -> Image.Image:
    return image.crop((0, 0, image.width, round(RESERVE * image.width / 1088)))


async def frame_of(feed) -> Image.Image:
    await feed.start()
    try:
        raw = feed.frame_bytes()
    finally:
        await feed.stop()
    side = round((len(raw) // 3) ** 0.5)
    return Image.frombytes("RGB", (side, side), raw)


def clock_ink(image: Image.Image) -> bool:
    """Light pixels in the middle of the band: where the idle clock sits."""
    middle = band(image).convert("L").crop((image.width // 4, 0, 3 * image.width // 4, band(image).height))
    return middle.getextrema()[1] > 200


async def test_a_card_feed_draws_the_clock_only_when_its_source_says_so():
    assert clock_ink(await frame_of(kit(True).feed("card")))
    assert not clock_ink(await frame_of(kit(False).feed("card")))


async def test_a_now_playing_feed_draws_the_clock_only_when_its_source_says_so():
    assert clock_ink(await frame_of(kit(True).feed("tv")))
    assert not clock_ink(await frame_of(kit(False).feed("tv")))


async def test_a_stream_overlay_feed_draws_the_clock_only_when_its_source_says_so():
    async def top_alpha(k: CardKit) -> tuple[int, int]:
        feed = k.overlay_feed("printer")
        await feed.start()
        try:
            raw = feed.frame_bytes()
        finally:
            await feed.stop()
        image = Image.frombytes("RGBA", (1088, len(raw) // 4 // 1088), raw)
        middle = image.crop((1088 // 4, 0, 3 * 1088 // 4, 60)).getchannel("A").getextrema()  # inside the top scrim
        return middle

    assert (await top_alpha(kit(True)))[1] == 255  # glyph pixels are opaque
    assert (await top_alpha(kit(False)))[1] < 255  # only the scrim's translucency


def test_the_editor_previews_follow_the_setting_too():
    on, off = kit(True), kit(False)
    assert clock_ink(on.frame("card").image) and not clock_ink(off.frame("card").image)


async def test_the_clock_off_frame_is_exactly_what_the_card_renderer_draws():
    off = await frame_of(kit(False).feed("card"))
    bare = CardRenderer(SIZE, TZ).render(DELIVERY, Ha(entities=DELIVERY_ENTITIES), T0, image=None,
                                         tile=lambda z, x, y: None, map_tiles=kit(False).settings().map_tiles,
                                         api_key=None).image
    assert ImageChops.difference(off, bare.convert("RGB")).getbbox() is None
