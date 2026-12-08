"""Pictures for image.* entities, from Home Assistant's REST image proxy.

`GET {base}/api/image_proxy/{entity_id}` with the long-lived token as a bearer header,
never in the URL, so it cannot reach a log line. Bodies are capped, decoding is guarded
against pixel bombs, and a picture is refetched only when the entity's state (its
last-updated timestamp) changes. A failure gives None and is not retried for a minute.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import warnings
from dataclasses import dataclass

import aiohttp
from PIL import Image, UnidentifiedImageError

from director.clock import Clock

_LOGGER = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
ALLOWED_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")
FETCH_TIMEOUT_S = 5.0
RETRY_AFTER_S = 60.0
_ENTITY = re.compile(r"^image\.[a-z0-9_]+$")


class _TooLarge(Exception):
    pass


@dataclass(frozen=True)
class _Entry:
    state_key: str
    image: Image.Image | None
    at: float  # monotonic time of the fetch


class HaImages:
    def __init__(self, session: aiohttp.ClientSession, base_url: str, token: str, clock: Clock) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._token = token
        self._clock = clock
        self._cache: dict[str, _Entry] = {}

    async def get(self, entity_id: str, state_key: str) -> Image.Image | None:
        """The entity's picture for this state, or None if it can't be fetched or decoded."""
        if not _ENTITY.match(entity_id):
            return None
        hit = self._cache.get(entity_id)
        if hit is not None and hit.state_key == state_key and (
                hit.image is not None or self._clock.monotonic() - hit.at < RETRY_AFTER_S):
            return hit.image
        image = await self._fetch(entity_id)
        self._cache[entity_id] = _Entry(state_key, image, self._clock.monotonic())
        return image

    async def _fetch(self, entity_id: str) -> Image.Image | None:
        url = f"{self._base}/api/image_proxy/{entity_id}"
        try:
            async with self._session.get(
                url, headers={"Authorization": f"Bearer {self._token}"},
                timeout=aiohttp.ClientTimeout(total=FETCH_TIMEOUT_S), allow_redirects=False,
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning("Home Assistant image %s: HTTP %d", entity_id, resp.status)
                    return None
                body = await _read_capped(resp)
        except _TooLarge:
            _LOGGER.warning("Home Assistant image %s is over %d bytes", entity_id, MAX_IMAGE_BYTES)
            return None
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
            _LOGGER.warning("Home Assistant image %s: %s", entity_id, type(exc).__name__)
            return None
        image = await asyncio.to_thread(decode_image, body)
        if image is None:
            _LOGGER.warning("Home Assistant image %s could not be decoded", entity_id)
        return image


async def _read_capped(resp: aiohttp.ClientResponse) -> bytes:
    if resp.content_length is not None and resp.content_length > MAX_IMAGE_BYTES:
        raise _TooLarge()
    chunks, total = [], 0
    async for chunk in resp.content.iter_chunked(64 * 1024):
        total += len(chunk)
        if total > MAX_IMAGE_BYTES:
            raise _TooLarge()
        chunks.append(chunk)
    return b"".join(chunks)


def decode_image(body: bytes) -> Image.Image | None:
    """Decode untrusted bytes to RGBA, refusing anything over MAX_IMAGE_PIXELS before decoding.

    Only web formats are opened: some plugins (ICO, for one) decode an embedded image inside
    `Image.open`, before any size check could run. Pillow's own bomb warning is an error too.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(body), formats=ALLOWED_FORMATS) as img:
                width, height = img.size
                if width * height > MAX_IMAGE_PIXELS:
                    return None
                img.load()
                return img.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        return None
