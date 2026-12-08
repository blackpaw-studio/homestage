"""The app icon API. Every route sits behind the app-wide origin_guard.

    GET    /api/app-icons              each reported or uploaded app and its icon's source
    PUT    /api/app-icons/{bundle_id}  upload a PNG or JPEG (raw body, at most 1 MiB)
    GET    /api/app-icons/{bundle_id}  the shown icon as image/png
    DELETE /api/app-icons/{bundle_id}  remove the upload

Uploads are accepted only for bundle ids an Apple TV has reported. The body is read from the
stream with its own cap (the app-wide 64 KiB client_max_size still bounds every JSON route):
a declared Content-Length over the cap is refused before reading. The type is what Pillow
reads from the bytes; the Content-Type header is ignored. The decode runs off the event loop.
Errors are codes; no log line carries the body.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from aiohttp import web

from director.app_icons import valid_bundle_id
from director.app_icons.image import BadIcon
from director.app_icons.uploads import MAX_UPLOAD_BYTES, process_upload

_LOGGER = logging.getLogger(__name__)

READ_CHUNK = 64 * 1024
STATUS = {"too_large": 413, "unsupported_type": 415, "bad_image": 400, "bad_size": 400}

Reported = Callable[[], Mapping[str, str | None]]  # bundle id -> app name, for every app an Apple TV reported


class IconsLike(Protocol):
    def source(self, bundle_id: str) -> str | None: ...

    def png(self, bundle_id: str) -> bytes | None: ...

    def upload(self, bundle_id: str, data: bytes) -> None: ...

    def remove(self, bundle_id: str) -> bool: ...

    def uploaded(self) -> frozenset[str]: ...


def _error(code: str, status: int) -> web.Response:
    return web.json_response({"error": code}, status=status)


class _TooLarge(Exception):
    pass


async def read_capped(request: web.Request, limit: int) -> bytes:
    """The raw body, refusing a declared or streamed length over `limit` (raises _TooLarge)."""
    if request.content_length is not None and request.content_length > limit:
        raise _TooLarge
    chunks, total = [], 0
    while True:
        chunk = await request.content.read(READ_CHUNK)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > limit:
            raise _TooLarge
        chunks.append(chunk)


def install_app_icons(app: web.Application, icons: IconsLike, reported: Reported) -> None:
    def bundle_of(request: web.Request) -> str | web.Response:
        bundle_id = request.match_info["bundle_id"]
        return bundle_id if valid_bundle_id(bundle_id) else _error("bad_bundle_id", 400)

    async def listing(_request: web.Request) -> web.Response:
        names = dict(reported())
        bundles = sorted(set(names) | icons.uploaded())
        apps: list[dict[str, Any]] = [{"bundle_id": b, "name": names.get(b), "source": icons.source(b)}
                                      for b in bundles]
        return web.json_response({"apps": apps})

    async def put_icon(request: web.Request) -> web.Response:
        bundle_id = bundle_of(request)
        if isinstance(bundle_id, web.Response):
            return bundle_id
        if bundle_id not in reported():
            return _error("unknown_app", 404)
        try:
            body = await read_capped(request, MAX_UPLOAD_BYTES)
            png = await asyncio.to_thread(process_upload, body)
            icons.upload(bundle_id, png)
        except _TooLarge:
            return _error("too_large", 413)
        except BadIcon as exc:
            _LOGGER.info("refused an icon upload for %s: %s", bundle_id, exc.code)
            return _error(exc.code, STATUS.get(exc.code, 400))
        except OSError as exc:
            _LOGGER.error("could not store an icon upload for %s: %s", bundle_id, type(exc).__name__)
            return _error("save_failed", 500)
        return web.json_response({"bundle_id": bundle_id, "source": icons.source(bundle_id)})

    async def get_icon(request: web.Request) -> web.Response:
        bundle_id = bundle_of(request)
        if isinstance(bundle_id, web.Response):
            return bundle_id
        png = icons.png(bundle_id)
        if png is None:
            return _error("no_icon", 404)
        return web.Response(body=png, content_type="image/png",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})

    async def delete_icon(request: web.Request) -> web.Response:
        bundle_id = bundle_of(request)
        if isinstance(bundle_id, web.Response):
            return bundle_id
        try:
            removed = icons.remove(bundle_id)
        except OSError as exc:
            _LOGGER.error("could not remove the icon upload for %s: %s", bundle_id, type(exc).__name__)
            return _error("save_failed", 500)
        return web.json_response({"bundle_id": bundle_id, "source": icons.source(bundle_id), "removed": removed})

    app.router.add_get("/api/app-icons", listing)
    app.router.add_put("/api/app-icons/{bundle_id}", put_icon)
    app.router.add_get("/api/app-icons/{bundle_id}", get_icon)
    app.router.add_delete("/api/app-icons/{bundle_id}", delete_icon)
