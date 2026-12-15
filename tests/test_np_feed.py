"""NowPlayingFeed: when the Now Playing card re-renders, on the injected clock."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from director.card.feed import MIN_RENDER_INTERVAL_S, MINUTE_MARGIN_S as MARGIN
from director.card.np_feed import NpFeedDeps, NowPlayingFeed
from director.card.render import RenderResult
from director.now_playing_state import NpState
from tests.fakes import DEADLOCK_GUARD_S, FakeClock, settle
from tests.render_fakes import CountingPool

T0 = datetime(2026, 12, 7, 2, 14, 45, tzinfo=timezone.utc)
SIZE = 8
PLAYING = NpState(status="connected", play_state="playing", app_name="TV", title="Woe’s Hollow", position=10.0,
                  duration=600.0, artwork_hash="a1", updated_at=T0)


class FakeLive:
    """The Now Playing service as the feed sees it."""

    def __init__(self) -> None:
        self.states: dict[str, NpState] = {"den": PLAYING}
        self.names = {"den": "Den"}
        self.art: dict[str, Image.Image] = {}
        self.listeners: dict[int, Callable[[str], None]] = {}

    def state(self, device_id: str) -> NpState | None:
        return self.states.get(device_id)

    def artwork(self, device_id: str) -> Image.Image | None:
        return self.art.get(device_id)

    def name(self, device_id: str) -> str | None:
        return self.names.get(device_id)

    def add_listener(self, listener: Callable[[str], None]) -> Callable[[], None]:
        key = len(self.listeners) + 1
        self.listeners[key] = listener
        return lambda: self.listeners.pop(key, None) and None

    def notify(self, device_id: str) -> None:
        for listener in tuple(self.listeners.values()):
            listener(device_id)


class FakeRenderer:
    def __init__(self) -> None:
        self.calls: list[tuple[NpState, datetime, Image.Image | None, str]] = []
        self.fail = False

    def render(self, state: NpState, now: datetime, *, artwork: Image.Image | None, device: str,
               icon: Image.Image | None = None) -> RenderResult:
        if self.fail:
            raise ValueError("boom")
        self.calls.append((state, now, artwork, device))
        image = Image.new("RGB", (SIZE, SIZE), (len(self.calls) % 256, 0, 0))
        return RenderResult(image, None, (), None, state.play_state == "playing")


@pytest.fixture
async def rig():
    clock, live, renderer = FakeClock(T0), FakeLive(), FakeRenderer()
    feed = NowPlayingFeed("den", NpFeedDeps(renderer=renderer, live=live, clock=clock))
    yield clock, live, renderer, feed
    await feed.stop()


def times(renderer: FakeRenderer) -> list[float]:
    return [(now - T0).total_seconds() for _, now, _, _ in renderer.calls]


async def test_start_has_a_frame_ready_before_it_returns(rig) -> None:
    clock, live, renderer, feed = rig
    with pytest.raises(RuntimeError):
        feed.frame_bytes()
    await feed.start()
    assert len(feed.frame_bytes()) == SIZE * SIZE * 3
    assert renderer.calls[0][1:] == (T0, None, "Den")


async def test_it_renders_every_second_while_playing(rig) -> None:
    clock, live, renderer, feed = rig
    await feed.start()
    await clock.advance(3.2)
    assert times(renderer) == pytest.approx([0, 1 + MARGIN, 2 + MARGIN, 3 + MARGIN])  # just after each tick


async def test_while_paused_it_renders_only_as_each_minute_turns(rig) -> None:
    clock, live, renderer, feed = rig
    live.states["den"] = replace(PLAYING, play_state="paused")
    await feed.start()
    await clock.advance(14)  # 2:14:59
    assert times(renderer) == [0]
    await clock.advance(1.1)  # past 2:15:00 by the minute margin
    await clock.advance(60)
    assert [round(t, 2) for t in times(renderer)] == [0, 15.05, 75.05]


async def test_a_change_on_its_device_renders_at_once(rig) -> None:
    clock, live, renderer, feed = rig
    live.states["den"] = replace(PLAYING, play_state="paused")
    await feed.start()
    await clock.advance(5)
    live.states["den"] = replace(PLAYING, title="Hello, Ms. Cobel")
    live.notify("den")
    await clock.advance(0)
    assert times(renderer) == [0, 5]
    assert renderer.calls[-1][0].title == "Hello, Ms. Cobel"


async def test_a_burst_of_changes_folds_into_one_render_per_frame(rig) -> None:
    clock, live, renderer, feed = rig
    live.states["den"] = replace(PLAYING, play_state="paused")
    await feed.start()
    for _ in range(5):
        live.notify("den")
    await clock.advance(0.4)
    assert times(renderer) == [0]
    await clock.advance(0.2)
    assert times(renderer) == [0, 0.5]


async def test_changes_on_other_devices_are_ignored(rig) -> None:
    clock, live, renderer, feed = rig
    live.states["den"] = replace(PLAYING, play_state="paused")
    await feed.start()
    await clock.advance(5)
    live.notify("living-room")
    await clock.advance(1)
    assert times(renderer) == [0]


async def test_artwork_reaches_the_renderer_when_it_arrives(rig) -> None:
    clock, live, renderer, feed = rig
    live.states["den"] = replace(PLAYING, play_state="paused")
    await feed.start()
    art = Image.new("RGB", (16, 9))
    live.art["den"] = art
    live.notify("den")
    await clock.advance(1)
    assert renderer.calls[-1][2] is art


async def test_a_device_missing_from_the_library_renders_waiting(rig) -> None:
    clock, live, renderer, feed = rig
    live.states.clear()
    live.names.clear()
    await feed.start()
    state, _, _, device = renderer.calls[0]
    assert (state.status, device) == ("connecting", "Apple TV")
    assert len(feed.frame_bytes()) == SIZE * SIZE * 3


async def test_a_render_failure_reaches_the_consumer(rig) -> None:
    clock, live, renderer, feed = rig
    await feed.start()
    renderer.fail = True
    await clock.advance(1.1)
    with pytest.raises(ValueError):
        feed.frame_bytes()


async def test_a_failing_first_render_raises_from_start(rig) -> None:
    clock, live, renderer, feed = rig
    renderer.fail = True
    with pytest.raises(ValueError):
        await feed.start()


async def test_stop_removes_the_listener_and_ends_the_ticks(rig) -> None:
    clock, live, renderer, feed = rig
    await feed.start()
    await feed.stop()
    assert live.listeners == {}
    await clock.advance(120)
    assert times(renderer) == [0]


def test_the_first_tick_lands_on_the_next_whole_second_of_the_position() -> None:
    from director.card.np_feed import to_next_second

    state = replace(PLAYING, position=10.25)
    assert to_next_second(state, T0) == pytest.approx(0.75 + MARGIN)
    assert to_next_second(state, T0 + timedelta(seconds=0.5)) == pytest.approx(0.25 + MARGIN)
    assert to_next_second(replace(PLAYING, position=None), T0) == pytest.approx(1 + MARGIN)


# ---- off the loop: the render pool -----------------------------------------------------------------------------


class GatedNpRenderer(FakeRenderer):
    """While `gate` is clear, blocks inside render on its render thread and tells the loop it has entered."""

    def __init__(self, loop) -> None:
        super().__init__()
        self.gate = threading.Event()
        self.gate.set()
        self.entered: asyncio.Queue[str] = asyncio.Queue()
        self.threads: list[str] = []
        self._loop = loop

    def render(self, state, now, *, artwork, device, icon=None):
        self.threads.append(threading.current_thread().name)
        self._loop.call_soon_threadsafe(self.entered.put_nowait, "np")
        assert self.gate.wait(DEADLOCK_GUARD_S)
        return super().render(state, now, artwork=artwork, device=device)


@pytest.fixture
async def pooled():
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
    clock, live = FakeClock(T0), FakeLive()
    live.states = {"den": replace(PLAYING, play_state="paused")}  # paused: no per-second ticks in the way
    renderer, pool = GatedNpRenderer(asyncio.get_running_loop()), CountingPool(executor)
    feed = NowPlayingFeed("den", NpFeedDeps(renderer=renderer, live=live, clock=clock, pool=pool))
    await feed.start()
    assert await pool.finished.get() == "np"
    yield clock, live, renderer, feed, pool
    renderer.gate.set()
    await feed.stop()
    executor.shutdown(wait=True, cancel_futures=True)


async def block_next(clock, live, renderer) -> None:
    renderer.gate.clear()
    live.notify("den")
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert await renderer.entered.get() == "np"


async def test_np_render_off_loop(pooled) -> None:
    clock, live, renderer, feed, pool = pooled
    await block_next(clock, live, renderer)
    assert await asyncio.create_task(asyncio.sleep(0, result="free")) == "free"
    renderer.gate.set()
    assert await pool.finished.get() == "np"
    assert all(name.startswith("render") for name in renderer.threads)


async def test_np_stop_discards(pooled) -> None:
    clock, live, renderer, feed, pool = pooled
    before = feed.frame_bytes()
    await block_next(clock, live, renderer)
    stopping = asyncio.create_task(feed.stop())
    await settle()
    assert not stopping.done()
    renderer.gate.set()
    await stopping
    await settle()
    assert feed.frame_bytes() == before and len(renderer.calls) == 2


async def test_np_ticks_coalesce(pooled) -> None:
    clock, live, renderer, feed, pool = pooled
    await block_next(clock, live, renderer)
    for _ in range(5):
        live.notify("den")
    await settle()
    renderer.gate.set()
    assert await pool.finished.get() == "np"
    await clock.advance(MIN_RENDER_INTERVAL_S)
    assert await pool.finished.get() == "np"
    await clock.advance(10 * MIN_RENDER_INTERVAL_S)
    assert pool.submitted == ["np", "np", "np"]  # the first frame, the blocked one, one follow-up
