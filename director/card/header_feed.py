"""The overlay of a stream with no overlay card: a transparent frame with only the shared header on it.

Every stream is composited so the header (the clock, later activities) can be drawn over it; this is the frame
that composite reads when the source has no progress panel. The inner frame never changes, so each minute only
the header is repainted.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from PIL import Image

from director.card.feed import to_next_minute
from director.card.panel_render import OVERLAY_SIZE
from director.card.render import RenderResult
from director.clock import Clock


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
        while True:
            await self._clock.sleep(to_next_minute(self._clock.now()))
            repainted = self._renderer.repaint(self._clock.now())
            if repainted is not None:
                self._frame = repainted.image.tobytes()
