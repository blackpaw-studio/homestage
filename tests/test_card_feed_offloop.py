"""CardFeed renders on the render pool: the loop stays free, one job per feed, ticks coalesce, stop discards."""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from director.card.feed import MIN_RENDER_INTERVAL_S, CardFeed, FeedDeps
from director.card.header.paint import HeaderPose
from director.card.header.renderer import HeaderedRenderer
from director.card.header.watch import BURST_INTERVAL_S
from director.card.render_pool import RenderPool
from director.map_tiles import MapTiles
from tests.fakes import DEADLOCK_GUARD_S, FakeClock, settle
from tests.test_card_feed import SOURCE, T0, TEMPLATE, FakeHa, FakeRenderer, ent


class Concurrency:
    """How many render jobs run at once, at most."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = 0
        self.most = 0

    def __enter__(self) -> None:
        with self._lock:
            self._active += 1
            self.most = max(self.most, self._active)

    def __exit__(self, *exc: object) -> None:
        with self._lock:
            self._active -= 1


class GatedRenderer(FakeRenderer):
    """A FakeRenderer that, while `gate` is clear, blocks inside render and tells the loop it has entered."""

    def __init__(self, loop: asyncio.AbstractEventLoop, concurrency: Concurrency) -> None:
        super().__init__()
        self.gate = threading.Event()
        self.gate.set()
        self.entered: asyncio.Queue[str] = asyncio.Queue()
        self.threads: list[str] = []
        self._loop = loop
        self._concurrency = concurrency

    def render(self, *args: Any, **kwargs: Any) -> Any:
        with self._concurrency:
            self.threads.append(threading.current_thread().name)
            self._loop.call_soon_threadsafe(self.entered.put_nowait, "render")
            assert self.gate.wait(DEADLOCK_GUARD_S)
            return super().render(*args, **kwargs)


class CountingPool(RenderPool):
    """Notes each job as it is submitted (on the loop) and as it finishes (back on the loop)."""

    def __init__(self, executor: ThreadPoolExecutor) -> None:
        super().__init__(executor, record=lambda kind, secs: self.finished.put_nowait(kind))
        self.submitted: list[str] = []
        self.finished: asyncio.Queue[str] = asyncio.Queue()

    async def run(self, kind: str, fn: Any, *args: Any) -> Any:
        self.submitted.append(kind)
        return await super().run(kind, fn, *args)


class Env:
    def __init__(self, renderer: Any = None) -> None:
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
        self.pool = CountingPool(self.executor)
        self.clock, self.ha = FakeClock(T0), FakeHa()
        self.concurrency = Concurrency()
        self.gated = GatedRenderer(asyncio.get_running_loop(), self.concurrency)
        self.feed = CardFeed(SOURCE, FeedDeps(renderer=renderer or self.gated, ha=self.ha, images=None, tiles=None,
                                              clock=self.clock, map_tiles=MapTiles(TEMPLATE, "a"), api_key=None,
                                              pool=self.pool))

    async def started(self) -> "Env":
        await self.feed.start()
        assert await self.pool.finished.get() == "card"
        return self

    async def block_next_render(self, pin: str = "1") -> None:
        """Change a referenced entity and let the render it causes start and block on the gate."""
        self.gated.gate.clear()
        self.ha.change("sensor.pin", ent(pin))
        await self.clock.advance(MIN_RENDER_INTERVAL_S)
        assert await self.gated.entered.get() == "render"

    async def close(self) -> None:
        self.gated.gate.set()
        await self.feed.stop()
        self.executor.shutdown(wait=True, cancel_futures=True)


@pytest.fixture
async def env():
    made: list[Env] = []

    async def make(renderer: Any = None) -> Env:
        made.append(Env(renderer))
        return await made[-1].started()

    yield make
    for e in made:
        await e.close()


async def test_render_runs_off_loop(env) -> None:
    e = await env()
    await e.block_next_render()
    assert await asyncio.create_task(asyncio.sleep(0, result="loop free")) == "loop free"
    e.gated.gate.set()
    assert await e.pool.finished.get() == "card"
    assert all(name.startswith("render") for name in e.gated.threads)


async def test_ticks_during_render_coalesce_to_one(env) -> None:
    e = await env()
    await e.block_next_render("1")
    for pin in "23456":
        e.ha.change("sensor.pin", ent(pin))
    await settle()
    e.gated.gate.set()
    assert await e.pool.finished.get() == "card"
    await e.clock.advance(MIN_RENDER_INTERVAL_S)
    assert await e.pool.finished.get() == "card"
    await e.clock.advance(10 * MIN_RENDER_INTERVAL_S)
    assert e.pool.submitted == ["card", "card", "card"]  # the first frame, the blocked one, one follow-up
    assert e.gated.calls[-1]["pin"] == ent("6")


class FlipSource:
    """A header source whose key the test flips; it draws nothing, so frames stay the inner renderer's."""

    def __init__(self, concurrency: Concurrency) -> None:
        self.key_now = "a"
        self.listeners: list[Any] = []
        self._concurrency = concurrency

    def key(self, now: Any) -> object:
        return self.key_now

    def shown(self, key: object) -> object:
        return key

    def add_listener(self, listener: Any) -> Any:
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def next_change(self, now: Any) -> None:
        return None

    def with_clock(self, on: bool) -> "FlipSource":
        return self

    def pose(self, now: Any, content: Any) -> HeaderPose:
        with self._concurrency:
            return HeaderPose(None)

    def flip(self, key: str) -> None:
        self.key_now = key
        for listener in list(self.listeners):
            listener()


async def test_repaint_never_overlaps_render(env) -> None:
    holder: list[FlipSource] = []

    class Late(Env):
        def __init__(self, renderer: Any = None) -> None:
            super().__init__()
            holder.append(FlipSource(self.concurrency))
            self.feed = CardFeed(SOURCE, FeedDeps(renderer=HeaderedRenderer(self.gated, holder[0], self.clock),
                                                  ha=self.ha, images=None, tiles=None, clock=self.clock,
                                                  map_tiles=MapTiles(TEMPLATE, "a"), api_key=None, pool=self.pool))

    e = Late()
    try:
        await e.started()
        await e.block_next_render()
        holder[0].flip("b")  # the header changes while the render is in flight
        await e.clock.advance(BURST_INTERVAL_S)
        e.gated.gate.set()
        assert await e.pool.finished.get() == "card"
        await e.clock.advance(BURST_INTERVAL_S)
        assert await e.pool.finished.get() == "header_repaint"
        assert e.pool.submitted == ["card", "card", "header_repaint"]
        assert e.concurrency.most == 1
    finally:
        await e.close()


async def test_stop_waits_and_publishes_nothing(env) -> None:
    e = await env()
    before = e.feed.frame_bytes()
    await e.block_next_render()
    stopping = asyncio.create_task(e.feed.stop())
    await settle()
    assert not stopping.done()  # it waits for the render in flight
    e.gated.gate.set()
    await stopping
    await settle()
    assert e.feed.frame_bytes() == before
    assert len(e.gated.calls) == 2  # the render did finish; its frame was discarded


async def test_worker_error_logs_feed_and_card(env, caplog) -> None:
    e = await env()
    e.gated.fail = ValueError("bad value")
    before = e.feed.frame_bytes()
    await e.block_next_render()
    e.gated.gate.set()
    assert await e.pool.finished.get() == "card"
    await settle()
    assert "card render failed: feed=card card=delivery: ValueError" in caplog.text
    with pytest.raises(ValueError):
        e.feed.frame_bytes()  # kept and raised to the consumer, as an inline failure always was
    e.gated.fail = None
    e.ha.change("sensor.pin", ent("2"))  # the next change tries again
    await e.clock.advance(MIN_RENDER_INTERVAL_S)
    assert await e.pool.finished.get() == "card"
    await settle()
    assert e.feed.frame_bytes() != before


async def test_refused_pool_does_not_crash_loop(env, caplog) -> None:
    e = await env()
    before = e.feed.frame_bytes()
    e.executor.shutdown(wait=True)
    caplog.set_level(logging.WARNING)
    e.ha.change("sensor.pin", ent("9"))
    await e.clock.advance(MIN_RENDER_INTERVAL_S)
    assert e.feed.frame_bytes() == before
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    await e.feed.stop()
