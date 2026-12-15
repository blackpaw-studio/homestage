"""CardSnapshots (E10): a card's preview frame as a JPEG, single-flight per source and kept 2 s.

No ffmpeg is involved: the frame comes from the same renderer the stream uses.
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from director.clock import Clock

SNAPSHOT_TTL_S = 2.0
JPEG_QUALITY = 85


class CardFrames(Protocol):
    async def preview(self, source_id: str) -> Image.Image:
        """Render one frame of a saved card. Raises LookupError for anything else."""
        ...

    async def jpeg(self, image: Image.Image) -> bytes:
        """`image` encoded as a JPEG (off the loop)."""
        ...


@dataclass(frozen=True)
class CardSnapshot:
    jpeg: bytes
    size: tuple[int, int]
    at: float


def encode_jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


class CardSnapshots:
    def __init__(self, frames: CardFrames, clock: Clock, ttl_s: float = SNAPSHOT_TTL_S) -> None:
        self._frames = frames
        self._clock = clock
        self._ttl_s = ttl_s
        self._cache: dict[str, CardSnapshot] = {}
        self._inflight: dict[str, asyncio.Future[CardSnapshot]] = {}
        self._generation = 0

    async def get(self, source_id: str) -> CardSnapshot:
        cached = self._cache.get(source_id)
        if cached is not None and self._clock.monotonic() - cached.at < self._ttl_s:
            return cached
        pending = self._inflight.get(source_id)
        if pending is None:
            pending = asyncio.ensure_future(self._make(source_id, self._generation))
            self._inflight = {**self._inflight, source_id: pending}
            pending.add_done_callback(lambda done: self._settle(source_id, done))
        return await asyncio.shield(pending)

    def _settle(self, source_id: str, done: asyncio.Future[CardSnapshot]) -> None:
        if self._inflight.get(source_id) is done:
            self._inflight = {k: v for k, v in self._inflight.items() if k != source_id}
        if not done.cancelled():
            done.exception()  # retrieved here so a failure nobody awaited is not logged

    def clear(self) -> None:
        """Forget cached frames, e.g. after a save, so the next preview shows the saved card."""
        self._cache = {}
        self._inflight = {}
        self._generation += 1

    async def _make(self, source_id: str, generation: int) -> CardSnapshot:
        image = await self._frames.preview(source_id)
        snap = CardSnapshot(await self._frames.jpeg(image), image.size, self._clock.monotonic())
        if generation == self._generation:  # a render begun before clear() is served but not kept
            self._cache = {**self._cache, source_id: snap}
        return snap
