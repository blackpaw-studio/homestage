"""RenderPool runs Pillow work on render threads with the loop free; RenderLane keeps one job per feed in flight."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from director.card.render_pool import RenderLane, RenderPool, RenderRefused, inline_pool
from tests.fakes import DEADLOCK_GUARD_S


class Gate:
    """A render that blocks on a threading.Event and tells the loop it has started, without sleeping."""

    def __init__(self, loop: asyncio.AbstractEventLoop, result: object = "frame") -> None:
        self._loop = loop
        self.started = asyncio.Event()
        self.release = threading.Event()
        self.result = result
        self.thread: str | None = None

    def __call__(self) -> object:
        self.thread = threading.current_thread().name
        self._loop.call_soon_threadsafe(self.started.set)
        assert self.release.wait(DEADLOCK_GUARD_S)
        return self.result


@pytest.fixture
def executor():
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="render")
    yield pool
    pool.shutdown(wait=True, cancel_futures=True)


async def test_runs_on_render_thread_and_loop_stays_free(executor) -> None:
    gate = Gate(asyncio.get_running_loop())
    job = asyncio.create_task(RenderPool(executor).run("card", gate))
    await gate.started.wait()

    async def other_work() -> str:
        await asyncio.sleep(0)
        return "done"

    assert await asyncio.create_task(other_work()) == "done"
    assert not job.done()
    gate.release.set()
    assert await job == "frame"
    assert gate.thread is not None and gate.thread.startswith("render")


async def test_lane_rejects_overlap(executor) -> None:
    lane, gate = RenderLane(RenderPool(executor)), Gate(asyncio.get_running_loop())
    first = asyncio.create_task(lane.run("card", gate))
    await gate.started.wait()
    with pytest.raises(RuntimeError, match="in flight"):
        await lane.run("card", lambda: "second")
    gate.release.set()
    assert await first == "frame"
    assert await lane.run("card", lambda: "next") == "next"


async def test_close_waits_for_inflight_and_discards(executor) -> None:
    lane, gate = RenderLane(RenderPool(executor)), Gate(asyncio.get_running_loop())
    caller = asyncio.create_task(lane.run("card", gate))
    await gate.started.wait()
    caller.cancel()  # a feed's stop cancels its loop first ...
    closing = asyncio.create_task(lane.close())  # ... then drains its lane
    await asyncio.sleep(0)
    assert not closing.done()
    gate.release.set()
    await closing
    with pytest.raises(asyncio.CancelledError):
        await caller
    with pytest.raises(RenderRefused):
        await lane.run("card", lambda: "late")


async def test_a_result_landing_after_close_is_refused(executor) -> None:
    lane, gate = RenderLane(RenderPool(executor)), Gate(asyncio.get_running_loop())
    caller = asyncio.create_task(lane.run("card", gate))
    await gate.started.wait()
    closing = asyncio.create_task(lane.close())
    await asyncio.sleep(0)
    gate.release.set()
    await closing
    with pytest.raises(RenderRefused):
        await caller


async def test_close_swallows_an_inflight_error(executor) -> None:
    lane, loop = RenderLane(RenderPool(executor)), asyncio.get_running_loop()
    started, release = asyncio.Event(), threading.Event()

    def boom() -> None:
        loop.call_soon_threadsafe(started.set)
        release.wait(DEADLOCK_GUARD_S)
        raise ValueError("bad frame")

    caller = asyncio.create_task(lane.run("card", boom))
    await started.wait()
    caller.cancel()
    closing = asyncio.create_task(lane.close())
    release.set()
    await closing  # no raise


async def test_refused_after_shutdown(executor) -> None:
    pool = RenderPool(executor)
    executor.shutdown(wait=True)
    with pytest.raises(RenderRefused):
        await pool.run("card", lambda: "frame")


async def test_records_kind_and_wall_time() -> None:
    ticks = iter([1.0, 1.25])
    recorded: list[tuple[str, float]] = []
    pool = RenderPool(inline_pool().executor, record=lambda kind, secs: recorded.append((kind, secs)),
                      perf=lambda: next(ticks))
    assert await pool.run("delivery", lambda x: x * 2, 21) == 42
    assert recorded == [("delivery", 0.25)]


async def test_a_worker_error_reaches_the_caller_and_is_timed() -> None:
    def boom() -> None:
        raise ValueError("bad frame")

    recorded: list[str] = []
    pool = RenderPool(inline_pool().executor, record=lambda kind, secs: recorded.append(kind))
    with pytest.raises(ValueError, match="bad frame"):
        await pool.run("card", boom)
    assert recorded == ["card"]
