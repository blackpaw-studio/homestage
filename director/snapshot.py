"""One-frame grabs from the source for the crop editor, cached and single-flight.

A full-frame HEVC decode runs next to the live encode in a small memory budget,
so grabs are capped to one decoder thread, shared between concurrent requests
and cached for a short TTL.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from director.clock import Clock
from director.ffmpeg_args import ffmpeg_input_args
from director.settings import FrameSize
from director.redact import redact_urls

_LOGGER = logging.getLogger(__name__)

GRAB_TIMEOUT_S = 15.0
CACHE_TTL_S = 30.0
MAX_JPEG_BYTES = 16 * 1024 * 1024
MEMO_ENTRIES = 8
# ffmpeg grabs in flight at once across every URL (each URL is also single-flight).
MAX_CONCURRENT_GRABS = 1

Spawn = Callable[..., Awaitable[Any]]

_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}  # frame headers, not DHT/JPG/DAC


class GrabFailed(Exception):
    """ffmpeg could not produce a frame. The message never contains the source URL."""


class GrabTimeout(GrabFailed):
    pass


@dataclass(frozen=True)
class Snapshot:
    jpeg: bytes
    size: FrameSize


def jpeg_size(data: bytes) -> FrameSize:
    """Width and height from the first SOF segment. Raises ValueError if there isn't one."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            raise ValueError("corrupt JPEG segment")
        marker = data[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:  # standalone markers
            pos += 2
            continue
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        if marker in _SOF_MARKERS:
            if length < 8 or pos + 9 > len(data):
                raise ValueError("truncated JPEG header")
            height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
            if not width or not height:
                raise ValueError("JPEG has a zero dimension")
            return FrameSize(width, height)
        pos += 2 + length
    raise ValueError("no frame header in JPEG")


def grab_argv(url: str) -> list[str]:
    return [
        "ffmpeg", "-nostdin", "-loglevel", "error", *ffmpeg_input_args(url),
        "-threads", "1", "-i", url, "-frames:v", "1", "-f", "image2pipe", "-c:v", "mjpeg", "-",
    ]


class Grabber(Protocol):
    async def grab(self, url: str) -> Snapshot: ...


class FrameGrabber:
    def __init__(self, spawn: Spawn, clock: Clock, timeout_s: float = GRAB_TIMEOUT_S) -> None:
        self._spawn = spawn
        self._clock = clock
        self._timeout_s = timeout_s

    async def grab(self, url: str) -> Snapshot:
        try:
            proc = await self._spawn(
                *grab_argv(url),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise GrabFailed(f"cannot start ffmpeg: {exc.strerror}") from None
        out, err = await self._communicate(proc)
        if proc.returncode != 0:
            _LOGGER.warning("snapshot ffmpeg exited %s: %s", proc.returncode,
                            redact_urls(err.decode(errors="replace").strip())[-300:])
            raise GrabFailed(f"ffmpeg exited {proc.returncode}")
        if not out or len(out) > MAX_JPEG_BYTES:
            raise GrabFailed("ffmpeg produced no usable frame")
        try:
            return Snapshot(out, jpeg_size(out))
        except ValueError as exc:
            raise GrabFailed(f"ffmpeg output is not a valid JPEG ({exc})") from None

    async def _communicate(self, proc: Any) -> tuple[bytes, bytes]:
        work = asyncio.create_task(proc.communicate())
        timer = asyncio.create_task(self._clock.sleep(self._timeout_s))
        try:
            await asyncio.wait({work, timer}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            raise GrabTimeout(f"no frame within {self._timeout_s:.0f} s")
        finally:
            timer.cancel()
            if not work.done():
                proc.kill()
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                await proc.wait()


class SnapshotCache:
    """Latest snapshot per source URL, shared between concurrent callers.

    Only the most recent URL's JPEG is kept; frame sizes are remembered per URL
    for longer so a crop save doesn't need another decode.
    """

    def __init__(self, grabber: Grabber, clock: Clock, ttl_s: float = CACHE_TTL_S,
                 max_concurrent: int = MAX_CONCURRENT_GRABS) -> None:
        self._grabber = grabber
        self._slots = asyncio.Semaphore(max_concurrent)
        self._clock = clock
        self._ttl_s = ttl_s
        self._cached: tuple[str, float, Snapshot] | None = None
        self._inflight: dict[str, asyncio.Task[Snapshot]] = {}
        self._sizes: dict[str, FrameSize] = {}

    def known_frame_size(self, url: str) -> FrameSize | None:
        return self._sizes.get(url)

    async def frame_size(self, url: str) -> FrameSize:
        """Memoised size, else one (single-flight) probe grab. Raises GrabFailed."""
        return self._sizes.get(url) or (await self.get(url)).size

    async def get(self, url: str) -> Snapshot:
        if self._cached is not None:
            cached_url, taken, snap = self._cached
            if cached_url == url and self._clock.monotonic() - taken < self._ttl_s:
                return snap
        task = self._inflight.get(url)
        if task is None:
            task = asyncio.create_task(self._fetch(url))
            self._inflight[url] = task
            task.add_done_callback(lambda t, u=url: self._finished(u, t))
        # Shielded so one caller disconnecting doesn't cancel the grab the others share.
        return await asyncio.shield(task)

    async def _fetch(self, url: str) -> Snapshot:
        async with self._slots:
            snap = await self._grabber.grab(url)
        self._cached = (url, self._clock.monotonic(), snap)
        self._remember(url, snap.size)
        return snap

    def _finished(self, url: str, task: asyncio.Task) -> None:
        self._inflight.pop(url, None)
        if not task.cancelled():
            task.exception()  # mark retrieved; waiters see it through the shield

    def _remember(self, url: str, size: FrameSize) -> None:
        self._sizes.pop(url, None)
        self._sizes[url] = size
        while len(self._sizes) > MEMO_ENTRIES:
            self._sizes.pop(next(iter(self._sizes)))
