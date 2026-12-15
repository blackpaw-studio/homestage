"""Doubles for render-pool tests: a concurrency meter and a pool that reports each job's submit and finish."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Executor
from typing import Any

from director.card.render_pool import InlineExecutor, RenderPool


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


class CountingPool(RenderPool):
    """Notes each job as it is submitted (on the loop) and as it finishes (back on the loop)."""

    def __init__(self, executor: Executor) -> None:
        super().__init__(executor, record=lambda kind, secs: self.finished.put_nowait(kind))
        self.submitted: list[str] = []
        self.finished: asyncio.Queue[str] = asyncio.Queue()

    async def run(self, kind: str, fn: Any, *args: Any) -> Any:
        self.submitted.append(kind)
        return await super().run(kind, fn, *args)


class SignallingAsyncLock(asyncio.Lock):
    """An asyncio.Lock that sets `contended` when a caller finds it held and has to wait."""

    def __init__(self, contended: asyncio.Event) -> None:
        super().__init__()
        self._contended = contended

    async def acquire(self) -> bool:
        if self.locked():
            self._contended.set()
        return await super().acquire()


def inline_counting_pool() -> CountingPool:
    """A CountingPool that runs each job on the loop's own thread, at once."""
    return CountingPool(InlineExecutor())
