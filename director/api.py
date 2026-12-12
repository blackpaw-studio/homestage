"""LAN-only control API (unauthenticated in v1; bind it to the LAN interface)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

from aiohttp import web

from director.receiver_runtime import ReceiverNotReady
from director.rules import MAX_CAP_MIN
from director.settings import NoSource, UnknownSource

STATUS_FIELDS = (
    "state",
    "current_window",
    "next_window",
    "last_end_reason",
    "retry_attempt",
    "backoff_until",
    "error",
)


class DirectorControl(Protocol):
    def status(self) -> Mapping[str, Any]: ...

    async def play_now(self, source_id: str | None = None, duration_min: int | None = None) -> None: ...

    async def stop(self) -> None: ...

    async def skip_today(self) -> None: ...


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def serialize_status(status: Mapping[str, Any]) -> dict[str, Any]:
    """Only whitelisted fields leave the process."""
    return {field: _jsonable(status.get(field)) for field in STATUS_FIELDS}


MAX_BODY_BYTES = 64 * 1024
_JSON = "application/json"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _netloc(value: str) -> str:
    try:
        return urlsplit(value).netloc.lower()
    except ValueError:
        return ""


def origin_guard(allowed_hosts: Iterable[str] | None = None):
    """Browser-facing protections for an unauthenticated LAN API.

    - Writes: a browser sends Origin on cross-site writes and its host must be the one it
      asked for (CSRF). A missing Origin (curl, scripts) is allowed.
    - With an allowlist, every write and every GET /api/* must also arrive on an allowed
      Host, and any Origin must be allowed too. A rebound hostname resolving to this
      server's LAN address passes the Origin==Host rule, so the Host list is what stops it.
    """
    hosts = None if allowed_hosts is None else frozenset(h.lower() for h in allowed_hosts)

    @web.middleware
    async def guard(request: web.Request, handler):
        origin = request.headers.get("Origin")
        writes = request.method not in _SAFE_METHODS
        origin_host = None if origin is None else _netloc(origin)
        if hosts is not None and (writes or request.path.startswith("/api/")):
            host = request.host.lower()
            if host not in hosts or (origin_host is not None and origin_host not in hosts):
                return web.json_response({"error": "forbidden_host"}, status=403)
        if writes and origin_host is not None and (not origin_host or origin_host != request.host.lower()):
            return web.json_response({"error": "forbidden_origin"}, status=403)
        return await handler(request)

    return guard


def _error(status: int, code: str) -> web.Response:
    return web.json_response({"error": code}, status=status)


async def _play_now_body(request: web.Request) -> tuple[str | None, int | None]:
    """The optional JSON body {source_id, duration_min}; no body (v1 curl) means the default source and length."""
    if not request.can_read_body:
        return None, None
    if request.content_type != _JSON:
        raise web.HTTPUnsupportedMediaType(text='{"error": "unsupported_media_type"}', content_type=_JSON)
    try:
        payload = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='{"error": "bad_json"}', content_type=_JSON) from None
    if not isinstance(payload, dict) or set(payload) - {"source_id", "duration_min"}:
        raise web.HTTPBadRequest(text='{"error": "bad_body"}', content_type=_JSON)
    source_id, duration_min = payload.get("source_id"), payload.get("duration_min")
    if not (source_id is None or isinstance(source_id, str)) or not (
            duration_min is None or _is_minutes(duration_min)):
        raise web.HTTPBadRequest(text='{"error": "bad_body"}', content_type=_JSON)
    return source_id, duration_min


def _is_minutes(value: Any) -> bool:
    return type(value) is int and 1 <= value <= MAX_CAP_MIN


def build_api_app(control: DirectorControl, allowed_hosts: Iterable[str] | None = None) -> web.Application:
    def command(action: Callable[[], Awaitable[None]]):
        async def handler(_request: web.Request) -> web.Response:
            try:
                await action()
            except ReceiverNotReady:
                return _error(409, "receiver_not_ready")
            return web.json_response({"ok": True, "status": serialize_status(control.status())})

        return handler

    async def play_now(request: web.Request) -> web.Response:
        source_id, duration_min = await _play_now_body(request)
        try:
            await control.play_now(source_id, duration_min)
        except UnknownSource:
            return _error(404, "unknown_source")
        except NoSource:
            return _error(409, "no_source")
        except ReceiverNotReady:
            return _error(409, "receiver_not_ready")
        return web.json_response({"ok": True, "status": serialize_status(control.status())})

    async def status(_request: web.Request) -> web.Response:
        return web.json_response(serialize_status(control.status()))

    async def healthz(_request: web.Request) -> web.Response:
        # Liveness only: a halted director (rejected creds) must not be restart-looped.
        return web.json_response({"ok": True})

    app = web.Application(middlewares=[origin_guard(allowed_hosts)], client_max_size=MAX_BODY_BYTES)
    app.router.add_get("/status", status)
    app.router.add_get("/healthz", healthz)
    app.router.add_post("/play-now", play_now)
    app.router.add_post("/stop", command(control.stop))
    app.router.add_post("/skip-today", command(control.skip_today))
    return app
