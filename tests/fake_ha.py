"""A scripted Home Assistant websocket API for HaClient tests (in-process aiohttp, loopback only)."""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import WSMsgType, web

TOKEN = "SENTINEL-HA-TOKEN-91c2"


class FakeHa:
    """Speaks the auth handshake, get_states, subscribe_entities and unsubscribe_events.

    `states` is a list of HA state objects. Tests push compressed entity events with
    `change()` and drop every connection with `drop()`.
    """

    def __init__(self, states: list[dict[str, Any]] | None = None, token: str = TOKEN) -> None:
        self.token = token
        self.ha_version = "2026.12.0"  # sent in both auth messages
        self.states = list(states or [])
        self.received: list[dict[str, Any]] = []
        self.connections = 0
        self.reject_auth = False
        self.answer_get_states = True
        # get_config's reply; None makes HA refuse the call (success: false).
        self.config: dict[str, Any] | None = {"latitude": 41.004081, "longitude": -122.4014,
                                              "time_zone": "America/Los_Angeles"}
        # Recorded history in HA's compressed history/history_during_period format:
        # entity_id -> [{"s": state, "a": attributes, "lu": epoch seconds}, ...].
        self.history: dict[str, list[dict[str, Any]]] = {}
        self.answer_history = True
        self.refuse_history = False
        # call_service replies, keyed by (domain, service): the `response` HA returns for return_response calls.
        self.service_responses: dict[tuple[str, str], Any] = {}
        self.answer_services = True
        self.refuse_services = False
        self._sockets: list[web.WebSocketResponse] = []
        self._subscriptions: dict[web.WebSocketResponse, tuple[int, list[str]]] = {}

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/api/websocket", self._handle)
        return app

    def sent(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.received if m.get("type") == kind]

    async def change(self, entity_id: str, state: str | None, attributes: dict[str, Any] | None = None,
                     removed_attributes: list[str] | None = None, lc: float = 1.0) -> None:
        """A compressed change: `"+"` carries the new state and/or changed attributes, `"-"` removals.

        The `"+".a` / `"-".a` keys mirror HA's subscribe_entities diff format (plan risk 3).
        """
        plus: dict[str, Any] = {"lc": lc} if state is not None else {"lu": lc}
        if state is not None:
            plus["s"] = state
        if attributes:
            plus["a"] = attributes
        diff: dict[str, Any] = {"+": plus}
        if removed_attributes:
            diff["-"] = {"a": removed_attributes}
        for ws, (sub_id, ids) in list(self._subscriptions.items()):
            if entity_id in ids and not ws.closed:
                await ws.send_json({"id": sub_id, "type": "event", "event": {"c": {entity_id: diff}}})

    async def remove(self, entity_id: str) -> None:
        for ws, (sub_id, ids) in list(self._subscriptions.items()):
            if entity_id in ids and not ws.closed:
                await ws.send_json({"id": sub_id, "type": "event", "event": {"r": [entity_id]}})

    async def send_raw(self, payload: Any) -> None:
        for ws in list(self._sockets):
            if not ws.closed:
                await ws.send_json(payload)

    async def drop(self) -> None:
        for ws in list(self._sockets):
            await ws.close()

    async def _handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connections += 1
        self._sockets.append(ws)
        try:
            await ws.send_json({"type": "auth_required", "ha_version": self.ha_version})
            auth = await ws.receive_json()
            self.received.append(auth)
            if self.reject_auth or auth.get("access_token") != self.token:
                await ws.send_json({"type": "auth_invalid", "message": "Invalid access token or password"})
                await ws.close()
                return ws
            await ws.send_json({"type": "auth_ok", "ha_version": self.ha_version})
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                await self._command(ws, msg.json())
        finally:
            self._sockets.remove(ws)
            self._subscriptions.pop(ws, None)
        return ws

    async def _command(self, ws: web.WebSocketResponse, msg: dict[str, Any]) -> None:
        self.received.append(msg)
        kind, msg_id = msg.get("type"), msg.get("id")
        if kind == "get_states":
            if self.answer_get_states:
                await ws.send_json({"id": msg_id, "type": "result", "success": True, "result": self.states})
        elif kind == "get_config":
            if self.config is None:
                await ws.send_json({"id": msg_id, "type": "result", "success": False,
                                    "error": {"code": "unauthorized", "message": "Unauthorized"}})
            else:
                await ws.send_json({"id": msg_id, "type": "result", "success": True, "result": self.config})
        elif kind == "subscribe_entities":
            ids = list(msg.get("entity_ids") or [])
            self._subscriptions[ws] = (msg_id, ids)
            await ws.send_json({"id": msg_id, "type": "result", "success": True, "result": None})
            initial = {s["entity_id"]: {"s": s["state"], "a": s.get("attributes", {}),
                                        **({"lc": s["lc"]} if "lc" in s else {})}
                       for s in self.states if s["entity_id"] in ids}
            await ws.send_json({"id": msg_id, "type": "event", "event": {"a": initial}})
        elif kind == "history/history_during_period":
            if self.refuse_history:
                await ws.send_json({"id": msg_id, "type": "result", "success": False,
                                    "error": {"code": "unauthorized", "message": "Unauthorized"}})
            elif self.answer_history:
                ids = list(msg.get("entity_ids") or [])
                await ws.send_json({"id": msg_id, "type": "result", "success": True,
                                    "result": {i: self.history[i] for i in ids if i in self.history}})
        elif kind == "call_service":
            if self.refuse_services:
                await ws.send_json({"id": msg_id, "type": "result", "success": False,
                                    "error": {"code": "home_assistant_error", "message": "Service failed"}})
            elif self.answer_services:
                key = (msg.get("domain"), msg.get("service"))
                await ws.send_json({"id": msg_id, "type": "result", "success": True,
                                    "result": {"context": {"id": "ctx"}, "response": self.service_responses.get(key)}})
        elif kind == "unsubscribe_events":
            if self._subscriptions.get(ws, (None,))[0] == msg.get("subscription"):
                self._subscriptions.pop(ws, None)
            await ws.send_json({"id": msg_id, "type": "result", "success": True, "result": None})
        else:
            await ws.send_json({"id": msg_id, "type": "result", "success": False,
                                "error": {"code": "unknown_command", "message": "Unknown command."}})


def state(entity_id: str, value: str, name: str | None = None, **attributes: Any) -> dict[str, Any]:
    attrs = dict(attributes) if name is None else {"friendly_name": name, **attributes}
    return {"entity_id": entity_id, "state": value, "attributes": attrs}


async def until(predicate, rounds: int = 20000) -> None:
    """Yield to the loop (which also polls the loopback sockets) until predicate() holds."""
    for _ in range(rounds):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")
