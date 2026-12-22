"""Pictures for image.* entities, from Home Assistant's REST image proxy.

`GET {base}/api/image_proxy/{entity_id}` with the long-lived token as a bearer header,
never in the URL, so it cannot reach a log line. Bodies are capped, decoding is guarded
against pixel bombs, and a picture is refetched only when the entity's state (its
last-updated timestamp) changes. A failure gives None and is not retried for a minute.

`HaMediaArt` does the same for a media player's artwork: only the player's own relative
`/api/media_player_proxy/<entity_id>` path (see `ha_media.artwork_path`), fetched without the
picture's `?token=` query and never logged, since that query is a credential too.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import warnings
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import aiohttp
from PIL import Image, UnidentifiedImageError

from director.clock import Clock
from director.ha_media import artwork_path

_LOGGER = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
ALLOWED_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")
FETCH_TIMEOUT_S = 5.0
RETRY_AFTER_S = 60.0
_ENTITY = re.compile(r"^image\.[a-z0-9_]+$")
MEDIA_ART_SIDE = 1088  # now_playing.ARTWORK_SIDE: the card never draws artwork larger than its own side
MEDIA_ART_CACHE = 16  # pictures kept; each is at most MEDIA_ART_SIDE² RGB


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
        body = await _get(self._session, f"{self._base}/api/image_proxy/{entity_id}", self._token, entity_id)
        if body is None:
            return None
        image = await asyncio.to_thread(decode_image, body)
        if image is None:
            _LOGGER.warning("Home Assistant image %s could not be decoded", entity_id)
        return image


class HaMediaArt:
    """A media player's artwork by its `entity_picture`, cached by that value. Never logs the picture."""

    def __init__(self, session: aiohttp.ClientSession, base_url: str, token: str, clock: Clock) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._token = token
        self._clock = clock
        self._cache: OrderedDict[str, _Entry] = OrderedDict()

    async def get(self, entity_id: str, picture: str) -> Image.Image | None:
        """The artwork, or None for a picture that is not this player's proxy path or can't be fetched."""
        path = artwork_path(entity_id, picture)
        if path is None:
            return None
        hit = self._cache.get(picture)
        if hit is not None and (hit.image is not None or self._clock.monotonic() - hit.at < RETRY_AFTER_S):
            self._cache.move_to_end(picture)
            return hit.image
        image = await self._fetch(entity_id, path)
        self._cache[picture] = _Entry(picture, image, self._clock.monotonic())
        self._cache.move_to_end(picture)
        while len(self._cache) > MEDIA_ART_CACHE:
            self._cache.popitem(last=False)
        return image

    async def _fetch(self, entity_id: str, path: str) -> Image.Image | None:
        body = await _get(self._session, f"{self._base}{path}", self._token, entity_id)
        if body is None:
            return None
        image = await asyncio.to_thread(_decode_art, body)
        if image is None:
            _LOGGER.warning("Home Assistant artwork for %s could not be decoded", entity_id)
        return image


async def _get(session: aiohttp.ClientSession, url: str, token: str, label: str) -> bytes | None:
    """The capped body of a 200, else None. Logs name `label` only: never the URL, token or body."""
    try:
        async with session.get(
            url, headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=FETCH_TIMEOUT_S), allow_redirects=False,
        ) as resp:
            if resp.status != 200:
                _LOGGER.warning("Home Assistant image %s: HTTP %d", label, resp.status)
                return None
            return await _read_capped(resp)
    except _TooLarge:
        _LOGGER.warning("Home Assistant image %s is over %d bytes", label, MAX_IMAGE_BYTES)
        return None
    except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
        _LOGGER.warning("Home Assistant image %s: %s", label, type(exc).__name__)
        return None


def _decode_art(body: bytes) -> Image.Image | None:
    """`decode_image`'s guards, then the shape the Now Playing card takes: RGB, at most the card's side."""
    image = decode_image(body)
    if image is None:
        return None
    rgb = image.convert("RGB")
    rgb.thumbnail((MEDIA_ART_SIDE, MEDIA_ART_SIDE), Image.LANCZOS)
    return rgb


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
    """Decode untrusted bytes to RGBA, refusing anything over MAX_IMAGE_PIXELS before decoding."""
    return open_untrusted(body, MAX_IMAGE_PIXELS, lambda img: img.convert("RGBA"))


def open_untrusted(body: bytes, max_pixels: int,
                   decode: Callable[[Image.Image], Image.Image]) -> Image.Image | None:
    """`decode` applied to the picture in `body`, or None if it is refused or broken. `decode` must load
    the pixels (e.g. by converting): the file is closed on return.

    Only web formats are opened: some plugins (ICO, for one) decode an embedded image inside
    `Image.open`, before any size check could run. Pillow's own bomb warning is an error too.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(body), formats=ALLOWED_FORMATS) as img:
                width, height = img.size
                if width * height > max_pixels:
                    return None
                return decode(img)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        return None
