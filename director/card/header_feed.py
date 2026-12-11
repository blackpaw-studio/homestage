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

    def frame_bytes(self) -> bytes:
        """The latest overlay frame as raw RGBA bytes."""
        if self._frame is None:
            raise RuntimeError("the header feed has not started")
        return self._frame

    async def start(self) -> None:
        self._frame = self._renderer.render(self._clock.now()).image.tobytes()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        """Repaint as each minute turns. A failure is logged (once per distinct error), kept from killing the
        loop, and retried after RETRY_S, so the clock never freezes on a stale frame."""
        retry = False
        while True:
            await self._pause(RETRY_S if retry else to_next_minute(self._clock.now()))
            try:
                repainted = self._renderer.repaint(self._clock.now())
                if repainted is not None:
                    self._frame = repainted.image.tobytes()
            except Exception as exc:
                self._report(exc)
                retry = True
            else:
                self._last_error = None
                retry = False

    async def _pause(self, seconds: float) -> None:
        try:
            await self._clock.sleep(seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._report(exc)
            await asyncio.sleep(seconds)  # a broken clock must not turn the loop into a spin

    def _report(self, exc: Exception) -> None:
        error = (type(exc), str(exc))
        if error != self._last_error:
            self._last_error = error
            _LOGGER.error("header repaint failed: %s: %s", type(exc).__name__, exc)
