"""Static HTTP server for the remux output dir: flat HLS files only."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web

CONTENT_TYPES = {
    ".m3u8": "application/vnd.apple.mpegurl",
    ".mp4": "video/mp4",
    ".m4s": "video/mp4",
}
# One path segment, no dot-leading names: rules out traversal and dotfiles.
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")


def build_hls_app(out_dir: str) -> web.Application:
    root = Path(out_dir).resolve()

    async def serve(request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        suffix = Path(name).suffix
        if not _SAFE_NAME.match(name) or suffix not in CONTENT_TYPES:
            raise web.HTTPNotFound()
        path = (root / name).resolve()
        if path.parent != root or not path.is_file():
            raise web.HTTPNotFound()
        headers = {"Content-Type": CONTENT_TYPES[suffix]}
        if suffix == ".m3u8":
            headers["Cache-Control"] = "no-cache"
        return web.FileResponse(path, headers=headers)

    app = web.Application()
    app.router.add_get("/{name}", serve)  # add_get also answers HEAD
    return app


class SiteLike(Protocol):
    async def cleanup(self) -> None: ...


StartSite = Callable[[Any, str, int], Awaitable[SiteLike]]


class HlsEndpoint:
    """The HLS listener, which moves with the receiver's bind address.

    `bind(ip)` starts the new site before cleaning up the old one, so a failed bind leaves
    the old site serving; rebinding the same address does nothing, and None unbinds.
    """

    def __init__(self, app: Any, port: int, start_site: StartSite) -> None:
        self._app = app
        self._port = port
        self._start_site = start_site
        self._site: SiteLike | None = None
        self._ip: str | None = None

    @property
    def bound_ip(self) -> str | None:
        return self._ip

    async def bind(self, ip: str | None) -> None:
        if ip == self._ip:
            return
        site = None if ip is None else await self._start_site(self._app, ip, self._port)
        old, self._site, self._ip = self._site, site, ip
        if old is not None:
            await old.cleanup()

    async def close(self) -> None:
        await self.bind(None)
