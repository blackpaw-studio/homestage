"""CameraPoll: the latest still from a camera, and when it was taken.

`tick` asks for a fresh still. A success replaces the image and stamps it with the time of that
fetch. A failure keeps the last good image until it is CAMERA_STALE_S old (monotonic), then drops it,
so a camera that has gone quiet shows no picture rather than a stale one. When to tick is the
caller's: the feed runs it every CAMERA_REFRESH_S.
"""

from __future__ import annotations

import logging

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from PIL import Image

from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

CAMERA_REFRESH_S = 5.0
CAMERA_STALE_S = 60.0


@dataclass(frozen=True)
class Snapshot:
    image: Image.Image
    at: datetime  # wall time of the fetch that produced the image


class CameraPoll:
    def __init__(self, fetch: Callable[[], Awaitable[Image.Image | None]], clock: Clock) -> None:
        self._fetch = fetch
        self._clock = clock
        self._last_ok = 0.0  # monotonic time of the last success
        self.current: Snapshot | None = None

    async def tick(self) -> bool:
        """Fetch once. True when `current` changed: a new image, or the old one dropped."""
        try:
            image = await self._fetch()
        except Exception as exc:  # a broken fetch is a failed one: the image still ages out
            _LOGGER.warning("camera still failed: %s", type(exc).__name__)
            image = None
        if image is not None:
            self._last_ok = self._clock.monotonic()
            self.current = Snapshot(image, self._clock.now())
            return True
        if self.current is not None and self._clock.monotonic() - self._last_ok >= CAMERA_STALE_S:
            self.current = None
            return True
        return False
