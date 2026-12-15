"""Card rendering off the event loop.

A full card render takes tens to hundreds of milliseconds of Pillow work. `RenderPool` runs that work on a dedicated
thread pool (separate from the default executor, which keeps image decodes) and times each job, failed ones too; the
timing is recorded back on the loop, so whoever records it stays single-threaded.

`RenderLane` is one feed's serial lane: at most one job in flight, so a feed's renders and repaints never overlap.
A feed's own loop task is what serializes its work; the lane asserts that and owns the shutdown: `close` waits for
the job in flight and discards whatever it returns, so nothing is published after a feed stops.

`InlineExecutor` runs a job synchronously on the calling thread. It is the default for tests and keeps fake-clock
traces deterministic.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from concurrent.futures import Executor, Future
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")

Record = Callable[[str, float], None]


class RenderRefused(Exception):
    """The pool or the lane is shutting down: the job was not run, or its result was discarded."""


@dataclass(frozen=True)
class _Failed:
    error: Exception


def _no_record(kind: str, secs: float) -> None:
    pass


class InlineExecutor(Executor):
    """Runs each job on the submitting thread, at once."""

    def __init__(self) -> None:
        self._shutdown = False

    def submit(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> Future[T]:
        if self._shutdown:
            raise RuntimeError("cannot schedule new futures after shutdown")
        future: Future[T] = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as exc:  # noqa: BLE001 - handed to the awaiting caller
            future.set_exception(exc)
        return future

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._shutdown = True


class RenderPool:
    """Runs render jobs on `executor`. `record(kind, secs)` gets each finished job's wall time, on the loop."""

    def __init__(self, executor: Executor, record: Record = _no_record,
                 perf: Callable[[], float] = time.perf_counter) -> None:
        self.executor = executor
        self._record = record
        self._perf = perf

    async def run(self, kind: str, fn: Callable[..., T], *args: Any) -> T:
        """`fn(*args)` on the pool. Raises RenderRefused when the pool has shut down; `fn`'s own errors pass up."""
        loop = asyncio.get_running_loop()
        try:
            job = loop.run_in_executor(self.executor, self._timed, fn, args)
        except RuntimeError as exc:  # the executor has shut down
            raise RenderRefused(str(exc)) from None
        outcome, secs = await job
        self._record(kind, secs)
        if isinstance(outcome, _Failed):
            raise outcome.error
        return outcome

    def _timed(self, fn: Callable[..., T], args: tuple[Any, ...]) -> tuple[T | _Failed, float]:
        """`fn(*args)` and its wall time. A job that raises is timed too: its error comes back as a _Failed."""
        start = self._perf()
        try:
            outcome: T | _Failed = fn(*args)
        except Exception as exc:  # noqa: BLE001 - re-raised on the loop, after the timing is recorded
            outcome = _Failed(exc)
        return outcome, self._perf() - start


def inline_pool() -> RenderPool:
    return RenderPool(InlineExecutor())


class RenderLane:
    """One feed's serial lane over a shared pool."""

    def __init__(self, pool: RenderPool) -> None:
        self._pool = pool
        self._inflight: asyncio.Task[Any] | None = None
        self._closed = False

    async def run(self, kind: str, fn: Callable[[], T]) -> T:
        """`fn()` on the pool. A caller cancelled while waiting leaves the job running for `close` to drain.
        Raises RenderRefused once the lane is closed, including for a result that lands after `close`."""
        if self._closed:
            raise RenderRefused("render lane closed")
        if self._inflight is not None:
            raise RuntimeError("a render is already in flight on this lane")
        job = asyncio.ensure_future(self._pool.run(kind, fn))
        self._inflight = job
        job.add_done_callback(self._finished)
        result = await asyncio.shield(job)
        if self._closed:
            raise RenderRefused("render lane closed")
        return result

    def _finished(self, job: asyncio.Task[Any]) -> None:
        if self._inflight is job:
            self._inflight = None

    async def close(self) -> None:
        """Refuse new jobs, wait for the one in flight and swallow its result or error."""
        self._closed = True
        job = self._inflight
        if job is None:
            return
        await asyncio.wait({job})
        if not job.cancelled():
            job.exception()  # retrieved, so it is never reported as unhandled
