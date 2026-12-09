"""Stills from camera.* entities, over Home Assistant's REST camera proxy.

`GET {base}/api/camera_proxy/{entity_id}` with the long-lived token as a bearer header, never
in the URL. `stream` opens `GET {base}/api/camera_proxy_stream/{entity_id}`, HA's MJPEG
(`multipart/x-mixed-replace`) stream, the same way, and yields its raw bytes for ffmpeg's stdin. It shares `ha_image`'s guarded `_get` (no redirects, capped body, logs name only the
entity) and decoder. There is no cache: a camera still is fetched fresh each call, and the
caller (`card.camera_poll`) owns the timing and what to do when a fetch fails.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aiohttp
from PIL import Image

from director.ha_image import _get, decode_image

_LOGGER = logging.getLogger(__name__)

_ENTITY = re.compile(r"^camera\.[a-z0-9_]+$")
STREAM_CONNECT_S = 5.0
STREAM_READ_S = 60.0  # no byte for this long: the stream is dead. A still camera sends nothing between
# frames (HA writes one only when the picture changes); the pump repeats its last frame meanwhile.
STREAM_CHUNK = 64 * 1024


class CameraStreamFailed(Exception):
    """The camera stream could not be opened. The message never holds the URL, path or token."""


class HaCamera:
    def __init__(self, session: aiohttp.ClientSession, base_url: str, token: str) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._token = token

    async def snapshot(self, entity_id: str) -> Image.Image | None:
        """The camera's current still, or None if it can't be fetched or decoded."""
        if not _ENTITY.match(entity_id):
            return None
        body = await _get(self._session, f"{self._base}/api/camera_proxy/{entity_id}", self._token, entity_id)
        if body is None:
            return None
        image = await asyncio.to_thread(decode_image, body)
        if image is None:
            _LOGGER.warning("Home Assistant camera %s could not be decoded", entity_id)
        return image

    @asynccontextmanager
    async def stream(self, entity_id: str) -> AsyncIterator[AsyncIterator[bytes]]:
        """The camera's MJPEG stream as raw byte chunks, multipart boundaries included.

        Raises CameraStreamFailed if it cannot be opened (bad id, non-200, redirect, not multipart,
        network error). Errors while reading propagate as aiohttp/timeout errors to the consumer.
        """
        if not _ENTITY.match(entity_id):
            raise CameraStreamFailed("not a camera entity")
        timeout = aiohttp.ClientTimeout(total=None, connect=STREAM_CONNECT_S, sock_read=STREAM_READ_S)
        try:
            resp = await self._session.get(
                f"{self._base}/api/camera_proxy_stream/{entity_id}",
                headers={"Authorization": f"Bearer {self._token}"}, timeout=timeout, allow_redirects=False)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
            raise CameraStreamFailed(f"camera stream could not connect: {type(exc).__name__}") from None
        try:
            if resp.status != 200:
                raise CameraStreamFailed(f"camera stream: HTTP {resp.status}")
            if not resp.content_type.startswith("multipart/"):
                raise CameraStreamFailed("camera stream is not multipart")
            yield resp.content.iter_chunked(STREAM_CHUNK)
        finally:
            resp.release()
