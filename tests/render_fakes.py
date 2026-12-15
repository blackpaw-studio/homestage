"""Doubles for render-pool tests: a concurrency meter and a pool that reports each job's submit and finish."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from director.card.render_pool import RenderPool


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

    def __init__(self, executor: ThreadPoolExecutor) -> None:
        super().__init__(executor, record=lambda kind, secs: self.finished.put_nowait(kind))
        self.submitted: list[str] = []
        self.finished: asyncio.Queue[str] = asyncio.Queue()

    async def run(self, kind: str, fn: Any, *args: Any) -> Any:
        self.submitted.append(kind)
        return await super().run(kind, fn, *args)
