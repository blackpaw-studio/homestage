"""A one-shot Home Assistant connection: does the token work, which version, which calendars.

`HaClient` reconnects forever and hides the version and why auth failed; `setup` needs one answer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import aiohttp

from director.config import HaConfig
from director.ha import Connect, WsLike
from director.redact import mask_url
from director.setup_cli.result import UnreachableError, UserError

PROBE_TIMEOUT_S = 20.0
_STATES_ID = 1


@dataclass(frozen=True)
class Calendar:
    entity_id: str
    name: str


@dataclass(frozen=True)
class HaReport:
    version: str | None
    calendars: tuple[Calendar, ...]  # all of them, by entity_id


async def probe(ha_cfg: HaConfig, token: str | None, ws_connect: Connect,
                timeout_s: float = PROBE_TIMEOUT_S) -> HaReport:
    """Connect, authenticate and read the states once.

    Raises UserError for a token that is missing or rejected, UnreachableError when Home Assistant
    does not answer as itself within `timeout_s`.
    """
    token = (token or "").strip()
    if not token:
        raise UserError(
            "ha_token_missing", f"{ha_cfg.token_env} is not set",
            f"create a long-lived access token in Home Assistant (your profile, Security), put it in .env "
            f"as {ha_cfg.token_env}=<token>, then run this step again")

    def unreachable(why: str) -> UnreachableError:
        return UnreachableError(
            "ha_unreachable", f"cannot talk to Home Assistant at {mask_url(ha_cfg.url)}: {why}",
            "check that Home Assistant is running and that ha.url in the director config is right")

    try:
        return await asyncio.wait_for(_converse(ha_cfg, token, ws_connect, unreachable), timeout_s)
    except TimeoutError:
        raise unreachable("timed out") from None
    except (aiohttp.ClientError, OSError) as exc:
        raise unreachable(type(exc).__name__) from None


async def _converse(ha_cfg: HaConfig, token: str, ws_connect: Connect,
                    unreachable: Callable[[str], UnreachableError]) -> HaReport:
    ws = await ws_connect(ha_cfg.ws_url)

    async def receive() -> dict[str, Any]:
        msg = await ws.receive()
        if msg.type != aiohttp.WSMsgType.TEXT:
            raise unreachable("the connection closed")
        try:
            payload = msg.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise unreachable("unexpected reply")
        return payload

    try:
        version = await _authenticate(ws, receive, ha_cfg, token, unreachable)
        await ws.send_json({"id": _STATES_ID, "type": "get_states"})
        while (reply := await receive()).get("id") != _STATES_ID or reply.get("type") != "result":
            pass
        if not reply.get("success") or not isinstance(reply.get("result"), list):
            raise UserError("ha_refused", "Home Assistant refused to list its entities",
                            "create the access token from an account that can see your entities, then update .env")
        return HaReport(version, _calendars(reply["result"]))
    finally:
        await ws.close()


async def _authenticate(ws: WsLike, receive, ha_cfg: HaConfig, token: str,
                        unreachable: Callable[[str], UnreachableError]) -> str | None:
    """The auth handshake; returns HA's version."""
    hello = await receive()
    if hello.get("type") != "auth_required":
        raise unreachable("unexpected reply")
    await ws.send_json({"type": "auth", "access_token": token})
    reply = await receive()
    if reply.get("type") == "auth_invalid":
        raise UserError(
            "ha_auth_invalid", "Home Assistant rejected the access token",
            f"create a new long-lived access token in Home Assistant, replace {ha_cfg.token_env} in .env, "
            f"then run this step again")
    if reply.get("type") != "auth_ok":
        raise unreachable("unexpected reply")
    version = reply.get("ha_version", hello.get("ha_version"))
    return version if isinstance(version, str) else None


def _calendars(states: list[Any]) -> tuple[Calendar, ...]:
    found = []
    for raw in states:
        entity_id = raw.get("entity_id") if isinstance(raw, dict) else None
        if not isinstance(entity_id, str) or not entity_id.startswith("calendar."):
            continue
        attributes = raw.get("attributes")
        name = attributes.get("friendly_name") if isinstance(attributes, dict) else None
        found.append(Calendar(entity_id, name if isinstance(name, str) and name else entity_id))
    return tuple(sorted(found, key=lambda calendar: calendar.entity_id))
