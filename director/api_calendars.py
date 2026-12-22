"""The CalDAV account check, for adding or editing an account in Settings.

    POST /api/calendar-sources/caldav/check  {server, username, password?, source_id?}
        200 {calendars: [{url, name, color}]}
        422 {error: "invalid", fields}    the same rules as saving the account
        429 {error: "busy"}               one check runs at a time
        502 {error: <reason>}             what the server, or the way to it, did
        503 {error: "shutting_down"}

A check is abandoned when its client goes away. Nothing is saved, and no answer or log line holds the password.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping

from aiohttp import web
from pydantic import ValidationError

from director.agenda.caldav import discover
from director.agenda.config import CalDavAccount, CalDavAccountPatch, CalendarSourceConfig, check_calendar_sources
from director.agenda.source import CalendarFailed
from director.user_http import UserHttp

_LOGGER = logging.getLogger(__name__)

CHECK_PATH = "/api/calendar-sources/caldav/check"
CHECK_TIMEOUT_S = 60.0  # all of discovery: each request has its own limit, but there are several
DISCONNECT_POLL_S = 0.25  # how often a running check looks whether its client is still there
_KEYS = frozenset({"server", "username", "password", "source_id"})
_JSON = "application/json"

Saved = Callable[[], tuple[CalendarSourceConfig, ...]]


class _Invalid(Exception):
    def __init__(self, fields: Mapping[str, str]) -> None:
        super().__init__("invalid")
        self.fields = fields


async def _read(request: web.Request) -> Mapping[str, object]:
    """The JSON body, or a ready-made error response raised."""
    if request.content_type != _JSON:
        raise web.HTTPUnsupportedMediaType(text='{"error": "unsupported_media_type"}', content_type=_JSON)
    try:
        payload = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='{"error": "bad_json"}', content_type=_JSON) from None
    if not isinstance(payload, dict) or set(payload) - _KEYS:
        raise web.HTTPBadRequest(text='{"error": "bad_body"}', content_type=_JSON)
    return payload


def _account(payload: Mapping[str, object], saved: tuple[CalendarSourceConfig, ...]) -> CalDavAccount:
    """The login to try, checked exactly as a save checks it: in particular, the stored password of
    `source_id` is used only for that account's own server and username."""
    fields = {key: value for key, value in payload.items() if key != "source_id"}
    try:
        patch = CalDavAccountPatch.model_validate(
            {**fields, "id": payload.get("source_id"), "kind": "caldav", "calendars": ()})
    except ValidationError as exc:
        raise _Invalid({"source_id" if err["loc"][0] == "id" else str(err["loc"][0]): err["msg"]
                        for err in exc.errors()}) from None
    errors: dict[str, str] = {}
    checked = check_calendar_sources((patch,), (patch.id or "new",), saved, errors)
    if errors:
        raise _Invalid({path.removeprefix("calendar_sources.0."): message for path, message in errors.items()})
    return checked[0]


async def _discover(http: UserHttp, account: CalDavAccount, timeout_s: float) -> web.Response:
    """What the server answered, as the response to give."""
    try:
        async with asyncio.timeout(timeout_s):
            found = await discover(http, account.server, account.username, account.password)
    except CalendarFailed as failed:
        return web.json_response({"error": failed.reason}, status=502)
    except TimeoutError:
        return web.json_response({"error": "timed out"}, status=502)
    except Exception as exc:  # the message may hold the address or a credential: log the type only
        _LOGGER.warning("CalDAV check failed (%s)", type(exc).__name__)
        return web.json_response({"error": "unreachable"}, status=502)
    return web.json_response({"calendars": [{"url": c.url, "name": c.name, "color": c.color} for c in found]})


def _gone(request: web.Request) -> bool:
    # The director's server does not cancel a handler whose client has left, so look for that here.
    return request.transport is None or request.transport.is_closing()


def _shutting_down() -> web.Response:
    return web.json_response({"error": "shutting_down"}, status=503)


class CalendarCheck:
    """The route's handler. It holds the one check in flight, so ``close`` can end it before ``http`` closes."""

    def __init__(self, http: UserHttp, saved: Saved, timeout_s: float) -> None:
        self._http, self._saved, self._timeout_s = http, saved, timeout_s
        self._job: asyncio.Task[web.Response] | None = None
        self._closed = False

    async def __call__(self, request: web.Request) -> web.Response:
        payload = await _read(request)
        try:
            account = _account(payload, self._saved())
        except _Invalid as exc:
            return web.json_response({"error": "invalid", "fields": exc.fields}, status=422)
        if self._closed:
            return _shutting_down()
        if self._job is not None and not self._job.done():
            return web.json_response({"error": "busy"}, status=429)
        job = self._job = asyncio.create_task(_discover(self._http, account, self._timeout_s))
        return await self._while_connected(request, job)

    async def _while_connected(self, request: web.Request, job: asyncio.Task[web.Response]) -> web.Response:
        try:
            while not job.done() and not _gone(request):
                await asyncio.wait({job}, timeout=DISCONNECT_POLL_S)
        finally:
            job.cancel()  # does nothing to a finished one
        await asyncio.wait({job})
        return _shutting_down() if job.cancelled() else job.result()  # nobody reads it if the client left

    async def close(self) -> None:
        """Refuse further checks and end the one in flight. It is final."""
        self._closed = True
        job = self._job
        if job is not None and not job.done():
            job.cancel()
            await asyncio.wait({job})


def install_calendar_check(app: web.Application, http: UserHttp, saved: Saved, *,
                           timeout_s: float = CHECK_TIMEOUT_S) -> CalendarCheck:
    """Add the route. Call before install_v2 (its catch-all stays last), and close the result before ``http``."""
    check = CalendarCheck(http, saved, timeout_s)
    app.router.add_post(CHECK_PATH, check.__call__)
    return check
