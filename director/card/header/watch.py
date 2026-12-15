"""HeaderWatch: tells a feed when the header alone changed, and repaints it without re-running the inner renderer.

A feed owns one per renderer. When an activity starts, ends or changes, the header's key changes and the feed
calls `repaint`: the cached inner frame with a fresh header, which costs a fraction of a full render. A change of
activity starts a transition, so `on_change` is told it is urgent and the feed paints it at once; the header then
reports `animating` until the transition settles, and the feed repaints at the burst rate meanwhile. A renderer
with no header (a test double) never reports a change.

Some changes need no event: the compact beside the island rotates on a timer. The watch keeps one wake-up on the
injected clock for the header's next change of its own, and looks again when it fires.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial
from typing import Any

from director.card.header.renderer import HeaderedRenderer, LiveRenderer
from director.card.render import RenderResult
from director.clock import Clock

from director.card import ENCODE_FPS

HEADER_INTERVAL_S = 1.0  # at most one header-only repaint per second, for a change within the same activity
# While the header moves, and for the change that starts it: two paints per encoded frame, so the frame the encoder
# takes is always a fresh one (a header-only paint costs ~10 ms) and no pose is ever written twice.
BURST_INTERVAL_S = 0.5 / ENCODE_FPS
WAKE_SLACK_S = 0.001  # a wake lands just past its deadline, so the change it is for has happened


class HeaderWatch:
    def __init__(self, renderer: Any, clock: Clock, on_change: Callable[[bool], None]) -> None:
        self._renderer = renderer if isinstance(renderer, (HeaderedRenderer, LiveRenderer)) else None
        self._clock = clock
        self._on_change = on_change
        self._seen: object = None
        self._remove: Callable[[], None] | None = None
        self._wake: asyncio.Task | None = None
        self._deadline: float | None = None  # when `_wake` fires, on the clock's monotonic reading

    def start(self) -> None:
        if self._renderer is not None and self._remove is None:
            self._remove = self._renderer.add_header_listener(self._heard)
            self.sync()

    def stop(self) -> None:
        remove, self._remove = self._remove, None
        if remove is not None:
            remove()
        self._cancel_wake()

    def sync(self) -> None:
        """Note the header as it is now: a full render has just painted it."""
        if self._renderer is not None:
            self._seen = self._renderer.header_key(self._clock.now())
            self._schedule()

    def _schedule(self) -> None:
        """Keep one wake-up for the header's next change of its own, if it has one and the watch is running."""
        assert self._renderer is not None
        due = None if self._remove is None else self._renderer.header_next_change(self._clock.now())
        deadline = None if due is None else self._clock.monotonic() + due + WAKE_SLACK_S
        if deadline is not None and self._deadline is not None and abs(deadline - self._deadline) < WAKE_SLACK_S:
            return  # the wake already set is the one wanted
        self._cancel_wake()
        if deadline is not None:
            self._deadline = deadline
            self._wake = asyncio.get_running_loop().create_task(self._sleep_then_look(due + WAKE_SLACK_S))

    async def _sleep_then_look(self, seconds: float) -> None:
        await self._clock.sleep(seconds)
        self._wake, self._deadline = None, None  # this task is done: looking again must not cancel it
        if self._remove is not None:
            self._heard()

    def _cancel_wake(self) -> None:
        wake, self._wake, self._deadline = self._wake, None, None
        if wake is not None and wake is not asyncio.current_task():
            wake.cancel()

    def repaint_job(self) -> Callable[[], RenderResult | None] | None:
        """Note the header as it is now (on the loop) and return the repaint for a render thread to run: the last
        inner frame under the header as it is now. None when there is no header to repaint."""
        if self._renderer is None:
            return None
        self.sync()
        return partial(self._renderer.repaint, self._clock.now())

    def repaint(self) -> RenderResult | None:
        """`repaint_job`, run here."""
        job = self.repaint_job()
        return None if job is None else job()

    def animating(self) -> bool:
        """Whether the header is mid-transition now."""
        return self._renderer is not None and self._renderer.header_animating(self._clock.now())

    def _heard(self) -> None:
        assert self._renderer is not None
        key = self._renderer.header_key(self._clock.now())
        if key != self._seen:
            urgent = self._renderer.header_shown(key) != self._renderer.header_shown(self._seen)
            self._seen = key
            self._on_change(urgent)
        self._schedule()
