"""A plain stream's header-only overlay: a transparent frame with just the shared header on it."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from PIL import Image

from director.card.feed import MINUTE_MARGIN_S
from director.card.header.tokens import RESERVE
from director.card.header_feed import RETRY_S, HeaderFeed, TransparentOverlay
from director.card.panel_render import OVERLAY_SIZE
from director.card.service import CardKit, with_header
from director.config import RetryConfig
from director.rules import StreamOverlay, StreamSource
from director.settings import EffectiveSettings
from tests.card_scenes import PANEL_CARD, TZ
from tests.fakes import DEADLOCK_GUARD_S, FakeClock, settle
from tests.render_fakes import CountingPool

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


class FlakyRepaint:
    """The real header renderer, whose repaint fails with `error` for the first `failures` calls."""

    def __init__(self, failures: int, error: Exception | None = None) -> None:
        self._inner = renderer()
        self.failures = failures
        self.error = error or RuntimeError("repaint broke")

    def render(self, *args, **kwargs):
        return self._inner.render(*args, **kwargs)

    def repaint(self, now):
        if self.failures > 0:
            self.failures -= 1
            raise self.error
        return self._inner.repaint(now)


async def test_a_repaint_that_fails_once_does_not_freeze_the_clock(caplog):
    clock = FakeClock(T0)
    feed = HeaderFeed(FlakyRepaint(failures=1), clock)
    await feed.start()
    try:
        before = feed.frame_bytes()
        await clock.advance(50 + MINUTE_MARGIN_S + 0.01)  # the minute turns and the repaint raises
        assert feed.frame_bytes() == before
        await clock.advance(RETRY_S + 0.1)  # the retry succeeds
        assert feed.frame_bytes() != before
        await clock.advance(60)  # and the loop is still alive for the next minute
        assert feed.frame_bytes() != Image.new("RGBA", OVERLAY_SIZE).tobytes()
        assert "repaint broke" in caplog.text
    finally:
        await feed.stop()


async def test_a_repaint_failure_logs_the_feed_and_its_source(caplog):
    clock = FakeClock(T0)
    feed = HeaderFeed(FlakyRepaint(failures=1), clock, source_id="porch-cam")
    await feed.start()
    try:
        await clock.advance(50 + MINUTE_MARGIN_S + 0.01)  # the minute turns and the repaint raises
        assert "header repaint failed: feed=header card=porch-cam: RuntimeError: repaint broke" in caplog.text
    finally:
        await feed.stop()


async def test_the_overlay_feed_of_a_plain_stream_carries_its_source_id(caplog):
    k = CardKit(renderer=TransparentOverlay(), ha=None, images=None, tiles=None, clock=FakeClock(T0),
                settings=lambda: EffectiveSettings(enabled=True, retry=RetryConfig(),
                                                   sources=(StreamSource(id="porch-cam", name="Porch",
                                                                         url="https://cam.example/p.m3u8"),),
                                                   rules=()),
                key_env=None, environ={}, new_header_renderer=lambda: FlakyRepaint(failures=1))
    clock = k.clock
    feed = k.overlay_feed("porch-cam")
    await feed.start()
    try:
        await clock.advance(50 + MINUTE_MARGIN_S + 0.01)
        assert "feed=header card=porch-cam" in caplog.text
    finally:
        await feed.stop()


async def test_the_same_failure_is_logged_once_however_often_it_repeats(caplog):
    clock = FakeClock(T0)
    feed = HeaderFeed(FlakyRepaint(failures=5), clock)
    await feed.start()
    try:
        await clock.advance(50 + MINUTE_MARGIN_S + 0.01)
        for _ in range(4):
            await clock.advance(RETRY_S + 0.1)
        assert len([r for r in caplog.records if "repaint broke" in r.getMessage()]) == 1
    finally:
        await feed.stop()


async def test_a_different_failure_is_logged_again(caplog):
    clock = FakeClock(T0)
    inner = FlakyRepaint(failures=1)
    feed = HeaderFeed(inner, clock)
    await feed.start()
    try:
        await clock.advance(50 + MINUTE_MARGIN_S + 0.01)
        inner.failures, inner.error = 1, ValueError("other trouble")
        await clock.advance(RETRY_S + 0.1)
        messages = [r.getMessage() for r in caplog.records]
        assert any("repaint broke" in m for m in messages) and any("other trouble" in m for m in messages)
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


async def test_a_plain_stream_draws_its_header_at_the_edge_its_source_says():
    async def inked_rows(position: str) -> tuple[bool, bool]:
        feed = kit(StreamSource(id="cam", name="Cam", url="rtsp://cam/x", header_position=position)).overlay_feed("cam")
        await feed.start()
        try:
            image = image_of(feed)
        finally:
            await feed.stop()
        return ink(image, (0, 0, W, RESERVE)), ink(image, (0, W - RESERVE, W, W))

    assert await inked_rows("top") == (True, False)
    assert await inked_rows("bottom") == (False, True)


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


# ---- off the loop: the render pool -----------------------------------------------------------------------------


class GatedHeader:
    """The real header renderer, whose paints block on `gate` (while clear) on their render thread."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._inner = renderer()
        self._loop = loop
        self.gate = threading.Event()
        self.gate.set()
        self.entered: asyncio.Queue[str] = asyncio.Queue()
        self.threads: list[str] = []

    def _enter(self) -> None:
        self.threads.append(threading.current_thread().name)
        self._loop.call_soon_threadsafe(self.entered.put_nowait, "paint")
        assert self.gate.wait(DEADLOCK_GUARD_S)

    def render(self, *args, **kwargs):
        self._enter()
        return self._inner.render(*args, **kwargs)

    def repaint(self, now):
        self._enter()
        return self._inner.repaint(now)


@pytest.fixture
async def pooled_header():
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
    clock, painter, pool = FakeClock(T0), GatedHeader(asyncio.get_running_loop()), CountingPool(executor)
    feed = HeaderFeed(painter, clock, pool=pool)
    await feed.start()
    assert await pool.finished.get() == "header_repaint"
    assert await painter.entered.get() == "paint"
    yield clock, painter, feed, pool
    painter.gate.set()
    await feed.stop()
    executor.shutdown(wait=True, cancel_futures=True)


async def block_at_the_minute(clock: FakeClock, painter: GatedHeader) -> None:
    painter.gate.clear()
    await clock.advance(50 + MINUTE_MARGIN_S + 0.01)
    assert await painter.entered.get() == "paint"


async def test_repaint_off_loop(pooled_header) -> None:
    clock, painter, feed, pool = pooled_header
    before = feed.frame_bytes()
    await block_at_the_minute(clock, painter)
    assert await asyncio.create_task(asyncio.sleep(0, result="free")) == "free"
    painter.gate.set()
    assert await pool.finished.get() == "header_repaint"
    await settle()
    assert feed.frame_bytes() != before
    assert all(name.startswith("render") for name in painter.threads)


async def test_stop_discards_inflight_repaint(pooled_header) -> None:
    clock, painter, feed, pool = pooled_header
    before = feed.frame_bytes()
    await block_at_the_minute(clock, painter)
    stopping = asyncio.create_task(feed.stop())
    await settle()
    assert not stopping.done()
    painter.gate.set()
    await stopping
    await settle()
    assert feed.frame_bytes() == before
