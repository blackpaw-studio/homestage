"""Static HTTP server for the remux output dir: flat HLS files, flat per-session dirs under it."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web
from aiohttp.typedefs import Handler

CONTENT_TYPES = {
    ".m3u8": "application/vnd.apple.mpegurl",
    ".mp4": "video/mp4",
    ".m4s": "video/mp4",
}
_LOGGER = logging.getLogger(__name__)
_LOG_FIELD_MAX = 120  # a logged request path or user agent is cut here
# The splicer names a session dir with uuid4().hex; only that shape is a session in a URL.
_SESSION_ID = re.compile(r"^[0-9a-f]{32}$")
# One path segment, no dot-leading names: rules out traversal and dotfiles.
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")


def _loggable(value: str | None) -> str:
    """A request-supplied string made safe for one log line: control characters out, length capped."""
    text = "-" if not value else "".join(c if c.isprintable() else "?" for c in value)
    return text[:_LOG_FIELD_MAX]


@web.middleware
async def _log_requests(request: web.Request, handler: Handler) -> web.StreamResponse:
    """One INFO line per request: who asked for what and what they got, to see what the receiver fetches."""
    status = 500
    try:
        response = await handler(request)
        status = response.status
        return response
    except web.HTTPException as exc:
        status = exc.status
        raise
    finally:
        _LOGGER.info("hls %s %s %d client=%s ua=%s", request.method, _loggable(request.path), status,
                     request.remote or "-", _loggable(request.headers.get("User-Agent")))


def build_hls_app(out_dir: str) -> web.Application:
    root = Path(out_dir).resolve()

    def locate(directory: Path, name: str) -> Path:
        suffix = Path(name).suffix
        if not _SAFE_NAME.match(name) or suffix not in CONTENT_TYPES:
            raise web.HTTPNotFound()
        # `directory` is built from the resolved root, so it differs from its own resolution when it is a symlink.
        path = (directory / name).resolve()
        if directory.resolve() != directory or path.parent != directory or not path.is_file():
            raise web.HTTPNotFound()
        return path

    def respond(path: Path) -> web.StreamResponse:
        # Everything is revalidated: a path can be reused (the setup preview's, and a receiver may keep
        # state per URL), and a validator-carrying 304 on the LAN costs nothing.
        headers = {"Content-Type": CONTENT_TYPES[path.suffix], "Cache-Control": "no-cache"}
        return web.FileResponse(path, headers=headers)

    async def serve(request: web.Request) -> web.StreamResponse:
        return respond(locate(root, request.match_info["name"]))

    async def serve_session(request: web.Request) -> web.StreamResponse:
        session = request.match_info["session"]
        if not _SESSION_ID.match(session):
            raise web.HTTPNotFound()
        return respond(locate(root / session, request.match_info["name"]))

    app = web.Application(middlewares=[_log_requests])
    app.router.add_get("/{name}", serve)  # add_get also answers HEAD
    app.router.add_get("/{session}/{name}", serve_session)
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
