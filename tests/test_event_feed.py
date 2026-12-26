"""EventFeed: one render per look at most, on the injected clock, and nothing that goes wrong ends the show."""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

import pytest
from PIL import Image

from director.card.event import feed as feed_module
from director.card.event.choreography import SONG_FADE_S, TICK_S
from director.card.event.feed import EventFeed
from director.card.event.model import RESUME_S, EventKit, EventSessions, EventSpec, Song
from director.card.event.scene import SONG_FROM_S
from director.card.event.song import ART_WAIT_S, PAUSE_HOLD_S, QUIET_HOLD_S
from director.card.event.song_layer import SongView
from director.card.render_pool import InlineExecutor, RenderPool, inline_pool
from director.now_playing_state import NpState
from tests.fakes import FakeClock, settle

T0 = datetime(2026, 12, 7, 18, 0, tzinfo=timezone.utc)
SIZE = 4
ART = Image.new("RGB", (4, 4), "teal")


def playing(title: str, art: str = "a1") -> NpState:
    return NpState(status="connected", play_state="playing", title=title, artist="Odd Meridian", artwork_hash=art)


@dataclass
class FakeLive:
    now: NpState | None = None
    art: Image.Image | None = field(default_factory=lambda: ART)

    def state(self, device_id: str) -> NpState | None:
        return self.now if device_id == "den" else None

    def artwork(self, device_id: str) -> Image.Image | None:
        return self.art

    def name(self, device_id: str) -> str | None:
        return None

    def add_listener(self, listener: Any) -> Any:
        raise AssertionError("the feed reads the player at each look; it never listens")


class FakeScene:
    """Notes what it is asked to draw; every frame it returns is different."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, SongView]] = []
        self.fail = False

    def frame(self, t: float, song: SongView) -> Image.Image:
        if self.fail:
            raise ValueError("boom")
        self.calls.append((t, song))
        return Image.new("RGB", (SIZE, SIZE), (len(self.calls) % 256, 0, 0))


class HeldExecutor(Executor):
    """Runs each job when the test lets it."""

    def __init__(self) -> None:
        self.jobs: list[tuple[Future, Any, tuple]] = []
        self.closed = False

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Future:
        future: Future = Future()
        self.jobs.append((future, fn, args))
        return future

    def release(self) -> None:
        jobs, self.jobs = self.jobs, []
        for future, fn, args in jobs:
            if future.set_running_or_notify_cancel():
                future.set_result(fn(*args))

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.closed = True


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.clock, self.live, self.scene = FakeClock(T0), FakeLive(), FakeScene()
        self.sessions, self.built = EventSessions(), []
        self.frames: Executor | None = None  # None: a new inline one per feed
        self.shared = inline_pool()
        self.feeds: list[EventFeed] = []
        monkeypatch.setattr(feed_module, "Scene", lambda spec, size: self.scene)
        monkeypatch.setattr(feed_module.SongLayer, "build", staticmethod(self._build))

    def _frame_pool(self) -> RenderPool:
        return RenderPool(InlineExecutor() if self.frames is None else self.frames)

    def _build(self, song: Song) -> Any:
        self.built.append(song)
        return song  # stands in for its own drawing

    def feed(self) -> EventFeed:
        kit = EventKit(self.live, lambda inner: inner, self.sessions, self._frame_pool, SIZE)
        feed = EventFeed("party", EventSpec("Rowan", 7, "den"), kit, self.clock, self.shared)
        self.feeds.append(feed)
        return feed

    async def look(self, feed: EventFeed, times: int = 1) -> bytes:
        for _ in range(times):
            await self.clock.advance(TICK_S)
            frame = feed.frame_bytes()
            await settle()
        return frame

    async def later(self, feed: EventFeed, seconds: float) -> None:
        """The show `seconds` on, with a few looks for a song to be built and swapped in."""
        await self.clock.advance(seconds)
        await self.look(feed, 4)

    @property
    def songs(self) -> list[str | None]:
        """Each title on show in turn, None for none."""
        titles = [None if v.new is None else v.new.title for _, v in self.scene.calls]
        return [t for i, t in enumerate(titles) if i == 0 or t != titles[i - 1]]


@pytest.fixture
async def rig(monkeypatch: pytest.MonkeyPatch):
    rig = Rig(monkeypatch)
    yield rig
    if isinstance(rig.frames, HeldExecutor):
        rig.frames.release()
    for feed in rig.feeds:
        await feed.stop()


async def test_start_has_a_frame_ready_before_it_returns(rig: Rig) -> None:
    feed = rig.feed()
    with pytest.raises(RuntimeError):
        feed.frame_bytes()
    await feed.start()
    assert len(feed.frame_bytes()) == SIZE * SIZE * 3
    assert rig.scene.calls[0][0] == 0.0


async def test_each_look_returns_the_ready_frame_and_starts_exactly_one_render(rig: Rig) -> None:
    feed = rig.feed()
    await feed.start()
    frames = [await rig.look(feed) for _ in range(5)]
    assert len(set(frames)) == 5
    assert [round(t / TICK_S) for t, _ in rig.scene.calls] == [0, 1, 2, 3, 4, 5]


async def test_nothing_is_drawn_unless_someone_looks(rig: Rig) -> None:
    feed = rig.feed()
    await feed.start()
    await rig.clock.advance(30)
    assert len(rig.scene.calls) == 1


async def test_a_slow_render_repeats_the_frame_then_catches_up(rig: Rig) -> None:
    feed = rig.feed()
    await feed.start()
    rig.frames = held = HeldExecutor()
    slow = rig.feed()
    starting = asyncio.create_task(slow.start())
    await settle()
    held.release()
    await starting
    first = await rig.look(slow)
    assert await rig.look(slow, 6) is first
    assert len(held.jobs) == 1
    held.release()
    await settle()
    assert await rig.look(slow) is not first
    held.release()
    await settle()
    drawn = [t for t, _ in rig.scene.calls]
    assert drawn == sorted(drawn)
    assert rig.clock.monotonic() - drawn[-1] < 2 * TICK_S
    assert slow.stats().late == 6


async def test_a_render_error_keeps_the_last_frame_and_recovers(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    feed = rig.feed()
    await feed.start()
    good = await rig.look(feed, 2)
    rig.scene.fail = True
    with caplog.at_level(logging.WARNING):
        frames = {await rig.look(feed, 1) for _ in range(40)}
    assert len(frames - {good}) <= 1  # the one already drawn when it began to fail
    assert len([r for r in caplog.records if "ValueError" in r.getMessage()]) == 1
    rig.scene.fail = False
    assert await rig.look(feed, 2) not in frames


async def test_a_broken_player_never_ends_the_show(rig: Rig) -> None:
    feed = rig.feed()
    await feed.start()
    rig.live.state = lambda device_id: 1 / 0
    assert await rig.look(feed) != await rig.look(feed)


async def test_a_failure_to_start_is_reported(rig: Rig) -> None:
    rig.scene.fail = True
    with pytest.raises(ValueError):
        await rig.feed().start()


async def test_coming_back_soon_carries_on_and_later_starts_over(rig: Rig) -> None:
    first = rig.feed()
    await first.start()
    await rig.look(first, 30)
    await first.stop()
    await rig.clock.advance(RESUME_S - 1)
    again = rig.feed()
    await again.start()
    assert rig.scene.calls[-1][0] > RESUME_S
    await again.stop()
    await rig.clock.advance(RESUME_S + 1)
    await rig.feed().start()
    assert rig.scene.calls[-1][0] == 0.0


async def test_a_song_joins_the_entrance_and_is_built_once(rig: Rig) -> None:
    rig.live.now = playing("Slow Carousel")
    feed = rig.feed()
    await feed.start()
    await rig.later(feed, 2.0)
    await rig.later(feed, 2.0)
    assert rig.songs == [None, "Slow Carousel"] or rig.songs == ["Slow Carousel"]
    assert rig.scene.calls[-1][1].since == SONG_FROM_S
    assert len(rig.built) == 1


async def test_songs_change_one_crossfade_at_a_time_and_only_the_latest_is_kept(rig: Rig) -> None:
    rig.live.now = playing("One")
    feed = rig.feed()
    await feed.start()
    await rig.later(feed, 2.0)
    await rig.later(feed, 4.0)
    for title in ("Two", "Three", "Four"):
        rig.live.now = playing(title)
        await rig.look(feed, 3)
    await rig.later(feed, 2.0)
    await rig.later(feed, 2.0)
    assert rig.songs[-3:] == ["One", "Two", "Four"]
    changes = sorted({v.since for _, v in rig.scene.calls if v.new is not None})
    assert all(b - a >= SONG_FADE_S for a, b in zip(changes, changes[1:]))
    swap = next(v for _, v in rig.scene.calls if v.new is not None and v.new.title == "Two")
    assert swap.old.title == "One"


async def test_a_pause_fades_the_song_out_after_a_minute(rig: Rig) -> None:
    rig.live.now = playing("One")
    feed = rig.feed()
    await feed.start()
    await rig.later(feed, 2.0)
    await rig.later(feed, 4.0)
    rig.live.now = replace(playing("One"), play_state="paused")
    await rig.look(feed)
    await rig.clock.advance(PAUSE_HOLD_S - 1)
    await rig.look(feed, 2)
    assert rig.scene.calls[-1][1].new.title == "One"
    await rig.clock.advance(1)
    await rig.look(feed, 2)
    leaving = rig.scene.calls[-1][1]
    assert (leaving.old.title, leaving.new) == ("One", None)


async def test_a_song_without_artwork_still_shows(rig: Rig) -> None:
    rig.live.art, rig.live.now = None, playing("One")
    feed = rig.feed()
    await feed.start()
    await rig.look(feed)
    await rig.later(feed, ART_WAIT_S)
    assert rig.scene.calls[-1][1].new.title == "One"


async def test_a_song_that_cannot_be_drawn_is_skipped_not_retried(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    tries = []

    def broken(song: Song) -> Any:
        tries.append(song)
        raise OSError("bad artwork")

    monkeypatch.setattr(feed_module.SongLayer, "build", staticmethod(broken))
    rig.live.now = playing("One")
    feed = rig.feed()
    await feed.start()
    await rig.clock.advance(SONG_FROM_S)
    frames = {await rig.look(feed) for _ in range(20)}
    assert len(frames) == 20 and rig.songs == [None]
    assert len(tries) == 1


async def test_stopping_leaves_no_task_and_no_thread(rig: Rig) -> None:
    before, threads = asyncio.all_tasks(), threading.active_count()
    rig.frames = ThreadPoolExecutor(max_workers=1)
    rig.live.now = playing("One")
    feed = rig.feed()
    await feed.start()
    for _ in range(3):
        feed.frame_bytes()
    await feed.stop()
    assert asyncio.all_tasks() == before
    assert threading.active_count() == threads
    await feed.stop()  # the remuxer may stop a feed twice


@pytest.fixture
def one_thread():
    """A feed's own executor with its thread running, as the director makes it."""
    executor = ThreadPoolExecutor(max_workers=1)
    executor.submit(int).result()
    yield executor
    executor.shutdown(wait=False)


def is_shut(executor: Executor) -> bool:
    try:
        executor.submit(int)
    except RuntimeError:
        return True
    return False


@pytest.mark.parametrize("step", ["setup", "first frame"])
async def test_a_failed_start_leaves_no_thread(rig: Rig, one_thread: Executor, step: str,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    rig.frames, rig.scene.fail = one_thread, True
    if step == "setup":
        monkeypatch.setattr(feed_module, "Scene", lambda spec, size: 1 / 0)
    feed = rig.feed()
    with pytest.raises((ValueError, ZeroDivisionError)):
        await feed.start()
    assert is_shut(one_thread)
    await feed.stop()  # the remuxer stops a feed that failed to start
    await feed.stop()


@pytest.mark.parametrize("step", ["setup", "first frame"])
async def test_a_cancelled_start_leaves_no_thread(rig: Rig, one_thread: Executor, step: str) -> None:
    held = HeldExecutor()
    if step == "setup":
        rig.shared, rig.frames = RenderPool(held), one_thread
    else:
        rig.frames = held
    feed = rig.feed()
    starting = asyncio.create_task(feed.start())
    await settle()
    starting.cancel()
    await settle()
    held.release()  # a drawing cannot be interrupted, only waited for
    with pytest.raises(asyncio.CancelledError):
        await starting
    assert is_shut(one_thread) if step == "setup" else held.closed
    await feed.stop()
    await feed.stop()


async def test_a_quiet_player_is_hidden_after_a_few_seconds(rig: Rig) -> None:
    rig.live.now = playing("One")
    feed = rig.feed()
    await feed.start()
    await rig.later(feed, 2.0)
    await rig.later(feed, 4.0)
    rig.live.now = None
    await rig.look(feed, 2)
    assert rig.scene.calls[-1][1].new.title == "One"
    await rig.clock.advance(QUIET_HOLD_S)
    await rig.look(feed, 2)
    assert rig.scene.calls[-1][1].new is None
