"""The overlay of a stream with no overlay card: a transparent frame with only the shared header on it.

Every stream is composited so the header (the clock, later activities) can be drawn over it; this is the frame
that composite reads when the source has no progress panel. The inner frame never changes, so each minute only
the header is repainted.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Protocol

from PIL import Image

from director.card.feed import to_next_minute
from director.card.header.watch import HEADER_INTERVAL_S, HeaderWatch
from director.card.panel_render import OVERLAY_SIZE
from director.card.render import RenderResult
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
    def __init__(self, renderer: HeaderRenderer, clock: Clock) -> None:
        self._renderer = renderer
        self._clock = clock
        self._frame: bytes | None = None
        self._task: asyncio.Task | None = None
        self._last_error: tuple[type, str] | None = None
        self._dirty = asyncio.Event()  # an activity changed, or the list was edited
        self._painted_at = 0.0
        self._watch = HeaderWatch(renderer, clock, self._dirty.set)

    def frame_bytes(self) -> bytes:
        """The latest overlay frame as raw RGBA bytes."""
        if self._frame is None:
            raise RuntimeError("the header feed has not started")
        return self._frame

    async def start(self) -> None:
        self._frame = self._renderer.render(self._clock.now()).image.tobytes()
        self._painted_at = self._clock.monotonic()
        self._watch.start()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._watch.stop()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        """Repaint as each minute turns, and when an activity changes (at most once a second). A failure is
        logged (once per distinct error), kept from killing the loop, and retried after RETRY_S, so the clock
        never freezes on a stale frame."""
        retry = False
        while True:
            await self._pause(RETRY_S if retry else to_next_minute(self._clock.now()))
            if self._dirty.is_set():
                held = self._painted_at + HEADER_INTERVAL_S - self._clock.monotonic()
                if held > 0:
                    await self._pause_plain(held)  # changes in the meantime fold into this repaint
            self._dirty.clear()
            try:
                self._watch.sync()
                repainted = self._renderer.repaint(self._clock.now())
                self._painted_at = self._clock.monotonic()
                if repainted is not None:
                    self._frame = repainted.image.tobytes()
            except Exception as exc:
                self._report(exc)
                retry = True
            else:
                self._last_error = None
                retry = False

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
            _LOGGER.error("header repaint failed: %s: %s", type(exc).__name__, exc)
