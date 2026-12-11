"""A plain stream's header-only overlay: a transparent frame with just the shared header on it."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from PIL import Image

from director.card.feed import MINUTE_MARGIN_S
from director.card.header.tokens import RESERVE
from director.card.header_feed import HeaderFeed, TransparentOverlay
from director.card.panel_render import OVERLAY_SIZE
from director.card.service import CardKit, with_header
from director.config import RetryConfig
from director.rules import StreamOverlay, StreamSource
from director.settings import EffectiveSettings
from tests.card_scenes import PANEL_CARD, TZ
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 6, 0, 30, 10, tzinfo=timezone.utc)
W, H = OVERLAY_SIZE


def renderer(clock: bool = True):
    return with_header(TransparentOverlay(), TZ).with_clock(clock)


def image_of(feed: HeaderFeed) -> Image.Image:
    return Image.frombytes("RGBA", OVERLAY_SIZE, feed.frame_bytes())


def ink(image: Image.Image, box: tuple[int, int, int, int]) -> bool:
    return image.crop(box).getchannel("A").getextrema()[1] > 0


async def test_the_frame_is_an_overlay_sized_rgba_frame_with_the_clock_in_the_header_band():
    feed = HeaderFeed(renderer(), FakeClock(T0))
    await feed.start()
    try:
        frame = image_of(feed)
        assert len(feed.frame_bytes()) == W * H * 4
        assert ink(frame, (0, 0, W, RESERVE))
        assert not ink(frame, (0, RESERVE, W, H))  # nothing below the header: no panel, so no frosting mask
    finally:
        await feed.stop()


async def test_with_the_clock_off_the_frame_is_fully_transparent():
    feed = HeaderFeed(renderer(clock=False), FakeClock(T0))
    await feed.start()
    try:
        assert not ink(image_of(feed), (0, 0, W, H))
    finally:
        await feed.stop()


async def test_the_clock_moves_on_when_the_minute_turns():
    clock = FakeClock(T0)
    feed = HeaderFeed(renderer(), clock)
    await feed.start()
    try:
        before = feed.frame_bytes()
        await clock.advance(30)
        assert feed.frame_bytes() == before  # same minute: nothing to redraw
        await clock.advance(20 + MINUTE_MARGIN_S + 0.01)
        assert feed.frame_bytes() != before
    finally:
        await feed.stop()


async def test_a_stopped_feed_stops_waiting_on_the_clock():
    clock = FakeClock(T0)
    feed = HeaderFeed(renderer(), clock)
    await feed.start()
    await feed.stop()
    await settle()
    await clock.advance(120)  # nothing left to wake: no error from a dead loop


# ---- the kit hands one out for a stream with no overlay card ----------------------------------------

PLAIN = StreamSource(id="cam", name="Cam", url="rtsp://cam/x")
PRINTER = StreamSource(id="printer", name="Printer", camera_entity="camera.printer",
                       overlay=StreamOverlay(card=PANEL_CARD))


def kit(*sources: StreamSource, header: bool = True) -> CardKit:
    settings = EffectiveSettings(enabled=True, retry=RetryConfig(), sources=sources, rules=())
    return CardKit(renderer=None, ha=None, images=None, tiles=None, clock=FakeClock(T0),  # type: ignore[arg-type]
                   settings=lambda: settings, key_env=None, environ={},
                   new_header_renderer=(lambda: with_header(TransparentOverlay(), TZ)) if header else None)


async def test_a_plain_stream_gets_a_header_only_feed_that_follows_its_clock_setting():
    for on in (True, False):
        feed = kit(StreamSource(id="cam", name="Cam", url="rtsp://cam/x", clock=on)).overlay_feed("cam")
        assert isinstance(feed, HeaderFeed)
        await feed.start()
        try:
            assert ink(image_of(feed), (0, 0, W, RESERVE)) is on
        finally:
            await feed.stop()


def test_each_activation_gets_its_own_feed():
    k = kit(PLAIN)
    assert k.overlay_feed("cam") is not k.overlay_feed("cam")


def test_a_stream_with_an_overlay_card_still_gets_its_panel_feed():
    from director.card.feed import CardFeed
    from director.card.panel_render import PanelCardRenderer

    k = kit(PRINTER)
    k = CardKit(**{**k.__dict__, "panel_renderer": with_header(PanelCardRenderer(TZ), TZ)})
    assert isinstance(k.overlay_feed("printer"), CardFeed)


@pytest.mark.parametrize("source_id", ["nope"])
def test_an_unknown_source_has_no_overlay_feed(source_id):
    with pytest.raises(LookupError):
        kit(PLAIN).overlay_feed(source_id)


def test_a_plain_stream_has_no_feed_when_headers_are_not_wired():
    with pytest.raises(LookupError):
        kit(PLAIN, header=False).overlay_feed("cam")
