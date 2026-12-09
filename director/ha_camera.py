"""Stills from camera.* entities, over Home Assistant's REST camera proxy.

`GET {base}/api/camera_proxy/{entity_id}` with the long-lived token as a bearer header, never
in the URL. It shares `ha_image`'s guarded `_get` (no redirects, capped body, logs name only the
entity) and decoder. There is no cache: a camera still is fetched fresh each call, and the
caller (`card.camera_poll`) owns the timing and what to do when a fetch fails.
"""

from __future__ import annotations

import asyncio
import logging
import re

import aiohttp
from PIL import Image

from director.ha_image import _get, decode_image

_LOGGER = logging.getLogger(__name__)

_ENTITY = re.compile(r"^camera\.[a-z0-9_]+$")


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
