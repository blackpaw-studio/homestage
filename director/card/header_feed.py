"""The overlay of a stream with no overlay card: a transparent frame with only the shared header on it.

Every stream is composited so the header (the clock, later activities) can be drawn over it; this is the frame
that composite reads when the source has no progress panel. The inner frame never changes, so each minute only
the header is repainted. The paints run on the render pool through this feed's lane; the header's bookkeeping stays
on the loop.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Any, Protocol

from PIL import Image

from director.card.feed import to_next_minute
from director.card.header.watch import BURST_INTERVAL_S, HEADER_INTERVAL_S, HeaderWatch
from director.card.panel_render import OVERLAY_SIZE
from director.card.render import RenderResult
from director.card.render_pool import RenderLane, RenderPool, RenderRefused, inline_pool
from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

RETRY_S = 1.0  # after a failed repaint: soon enough to matter, slow enough that a fault cannot spin


class HeaderRenderer(Protocol):
    """A `HeaderedRenderer` over `TransparentOverlay`."""

    def render(self, *args: Any, **kwargs: Any) -> RenderResult: ...

    def repaint(self, now: Any) -> RenderResult | None: ...


class TransparentOverlay:
    """The inner renderer: the overlay frame with nothing on it (RGBA, fully transparent)."""

    def render(self, *_: Any, **__: Any) -> RenderResult:
        return RenderResult(Image.new("RGBA", OVERLAY_SIZE, (0, 0, 0, 0)), None, ())


class HeaderFeed:
    def __init__(self, renderer: HeaderRenderer, clock: Clock, pool: RenderPool | None = None, *,
                 source_id: str = "-") -> None:
        self._renderer = renderer
        self._source_id = source_id  # the stream this overlay is for, in failure logs
        self._clock = clock
        self._lane = RenderLane(inline_pool() if pool is None else pool)
        self._frame: bytes | None = None
        self._task: asyncio.Task | None = None
        self._last_error: tuple[type, str] | None = None
        self._dirty = asyncio.Event()  # an activity changed, or the list was edited
        self._painted_at = 0.0
        self._urgent = False  # the change in hand starts a transition: it waits for nothing
        self._burst = False  # the header is mid-transition: its next step is due at the burst rate
        self._watch = HeaderWatch(renderer, clock, self._heard)

    def frame_bytes(self) -> bytes:
        """The latest overlay frame as raw RGBA bytes."""
        if self._frame is None:
            raise RuntimeError("the header feed has not started")
        return self._frame

    async def start(self) -> None:
        first = await self._lane.run("header_repaint", partial(self._renderer.render, self._clock.now()))
        self._frame = first.image.tobytes()
        self._painted_at = self._clock.monotonic()
        self._watch.start()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._watch.stop()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._lane.close()  # the paint in flight finishes; its frame is never published

    def _heard(self, urgent: bool) -> None:
        self._urgent = self._urgent or urgent
        self._dirty.set()

    async def _loop(self) -> None:
        """Repaint as each minute turns, and when an activity changes (at most once a second, but a transition
        starts at once and is repainted at the burst rate until it settles). A failure is
        logged (once per distinct error), kept from killing the loop, and retried after RETRY_S, so the clock
        never freezes on a stale frame. The pool refusing work (shutdown) ends the loop and keeps the last frame."""
        try:
            await self._run()
        except RenderRefused:
            pass

    async def _run(self) -> None:
        retry = False
        while True:
            await self._pause(RETRY_S if retry else to_next_minute(self._clock.now()))
            if self._dirty.is_set():
                gap = BURST_INTERVAL_S if self._urgent or self._burst else HEADER_INTERVAL_S
                held = self._painted_at + gap - self._clock.monotonic()
                if held > 0:
                    await self._pause_plain(held)  # changes in the meantime fold into this repaint
            self._dirty.clear()
            self._urgent = False
            try:
                self._watch.sync()
                repainted = await self._lane.run("header_repaint", partial(self._renderer.repaint, self._clock.now()))
                self._painted_at = self._clock.monotonic()
                if repainted is not None:
                    self._frame = repainted.image.tobytes()
                self._keep_moving()
            except RenderRefused:
                raise
            except Exception as exc:
                self._report(exc)
                retry = True
            else:
                self._last_error = None
                retry = False

    def _keep_moving(self) -> None:
        """While the header is mid-transition, the next frame is its next step."""
        self._burst = self._watch.animating()
        if self._burst:
            self._dirty.set()

    async def _pause(self, seconds: float) -> None:
        """Wait `seconds`, or less when the header is flagged as changed."""
        woken = asyncio.create_task(self._dirty.wait())
        timer = asyncio.create_task(self._clock.sleep(seconds))
        try:
            await asyncio.wait({woken, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (woken, timer):
                task.cancel()
            await asyncio.gather(woken, timer, return_exceptions=True)
        if timer.done() and not timer.cancelled() and timer.exception() is not None:
            self._report(timer.exception())
            await asyncio.sleep(seconds)  # a broken clock must not turn the loop into a spin

    async def _pause_plain(self, seconds: float) -> None:
        try:
            await self._clock.sleep(seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._report(exc)
            await asyncio.sleep(seconds)

    def _report(self, exc: Exception) -> None:
        error = (type(exc), str(exc))
        if error != self._last_error:
            self._last_error = error
            _LOGGER.error("header repaint failed: feed=header card=%s: %s: %s", self._source_id,
                          type(exc).__name__, exc)
