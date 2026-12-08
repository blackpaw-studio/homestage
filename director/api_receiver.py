"""Receiver setup API (the wizard). Every route sits behind the app-wide origin_guard.

Credentials are write-only: nothing here serializes a `Credentials`, and every error is a
code. In managed mode (the config file owns the receiver) every POST answers 409.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from director.config import DEFAULT_CLIENT_NAME, LAN_BIND_NETWORKS
from director.receiver_pyatv import Found
from director.receiver_setup import ReceiverSetup, SetupError

_LOGGER = logging.getLogger(__name__)
_JSON = "application/json"
PIN_RE = re.compile(r"^[0-9]{4}$")
MAX_FIELD = 256

STATUS_FOR = {
    "managed_by_config": 409, "busy": 409, "no_session": 409, "expired": 409, "not_paired": 409,
    "not_tested": 409, "receiver_busy": 409,
    "bad_pin": 400, "bad_ip": 400, "bad_address": 400, "bad_name": 400,
    "not_found": 404, "pin_mismatch": 422,
    "unreachable": 502, "refused": 502, "test_failed": 502, "save_failed": 500,
}


class BadRequest(Exception):
    def __init__(self, code: str = "bad_body") -> None:
        super().__init__(code)
        self.code = code


def _error(code: str) -> web.Response:
    return web.json_response({"error": code}, status=STATUS_FOR.get(code, 400))


async def _body(request: web.Request, required: tuple[str, ...] = (), optional: tuple[str, ...] = ()) -> dict:
    """A JSON object with only these string fields (an empty body is `{}`)."""
    if not request.can_read_body:
        payload: Any = {}
    elif request.content_type != _JSON:
        raise BadRequest("unsupported_media_type")
    else:
        try:
            payload = await request.json()
        except ValueError:
            raise BadRequest("bad_json") from None
    if not isinstance(payload, dict) or set(payload) - {*required, *optional} or set(required) - set(payload):
        raise BadRequest()
    for key, value in payload.items():
        if (value is not None or key in required) and (not isinstance(value, str) or len(value) > MAX_FIELD):
            raise BadRequest("bad_pin" if key == "pin" else "bad_ip" if key == "ip" else "bad_body")
    return payload


def private_ipv4(value: str) -> str:
    """A scan target: RFC 1918 IPv4 only, so the endpoint can't probe arbitrary hosts (plan D5)."""
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        raise BadRequest("bad_ip") from None
    if address.is_loopback or not any(address in net for net in LAN_BIND_NETWORKS):
        raise BadRequest("bad_ip")
    return value


def found_json(found: Found) -> dict[str, Any]:
    return {"id": found.airplay_service.identifier, "name": found.name, "model": found.model, "ip": found.ip,
            "homeview": found.homeview}


def receiver_json(setup: ReceiverSetup) -> dict[str, Any]:
    """GET /api/receiver: exactly the spec's keys, from the receiver in use."""
    runtime = setup.committed()
    return {
        "configured": runtime is not None,
        "managed_by_config": setup.managed,
        "name": None if runtime is None else runtime.name,
        "ip": None if runtime is None else runtime.device.ip,
        "model": None if runtime is None else runtime.model,
        "bind_ip": None if runtime is None else runtime.bind_ip,
        "client_name": None if runtime is None else runtime.device.client_name,
    }


Handler = Callable[[web.Request], Awaitable[web.Response]]


def _mutating(setup: ReceiverSetup, handler: Handler) -> Handler:
    async def wrapped(request: web.Request) -> web.Response:
        if setup.managed:
            return _error("managed_by_config")
        try:
            return await handler(request)
        except BadRequest as exc:
            status = 415 if exc.code == "unsupported_media_type" else 400
            return web.json_response({"error": exc.code}, status=status)
        except SetupError as exc:
            return _error(exc.code)

    return wrapped


def install_receiver(app: web.Application, setup: ReceiverSetup) -> None:
    """Add the /api/receiver routes. Call before install_v2 (its catch-all GET must stay last)."""

    async def get_receiver(_request: web.Request) -> web.Response:
        return web.json_response(receiver_json(setup))

    async def get_interfaces(_request: web.Request) -> web.Response:
        return web.json_response(setup.network())

    async def discover(request: web.Request) -> web.Response:
        await _body(request)
        return web.json_response({"receivers": [found_json(f) for f in await setup.discover()]})

    async def scan(request: web.Request) -> web.Response:
        body = await _body(request, required=("ip",))
        found = await setup.scan(private_ipv4(body["ip"]))
        return _error("not_found") if found is None else web.json_response({"receiver": found_json(found)})

    async def pair_start(request: web.Request) -> web.Response:
        body = await _body(request, required=("receiver",), optional=("client_name", "session_id"))
        client_name = (body.get("client_name") or "").strip() or DEFAULT_CLIENT_NAME
        session_id = await setup.start_pair(body["receiver"], client_name, session_id=body.get("session_id"))
        return web.json_response({"session_id": session_id})

    async def pair_finish(request: web.Request) -> web.Response:
        body = await _body(request, required=("session_id", "pin"))
        if not PIN_RE.fullmatch(body["pin"] or ""):
            raise BadRequest("bad_pin")
        await setup.finish(body["session_id"], body["pin"])
        return web.json_response({"ok": True})

    async def cancel(request: web.Request) -> web.Response:
        await _body(request)
        await setup.cancel()
        return web.json_response({"ok": True})

    async def test(request: web.Request) -> web.Response:
        body = await _body(request, required=("session_id", "bind_ip"))
        return web.json_response(await setup.test(body["session_id"], body["bind_ip"]))

    async def commit(request: web.Request) -> web.Response:
        body = await _body(request, required=("session_id",))
        await setup.commit(body["session_id"])
        return web.json_response(receiver_json(setup))

    app.router.add_get("/api/receiver", get_receiver)
    app.router.add_get("/api/receiver/interfaces", get_interfaces)
    for path, handler in (("discover", discover), ("scan", scan), ("pair/start", pair_start),
                          ("pair/finish", pair_finish), ("pair/cancel", cancel), ("test", test),
                          ("commit", commit), ("abort", cancel)):
        app.router.add_post(f"/api/receiver/{path}", _mutating(setup, handler))
