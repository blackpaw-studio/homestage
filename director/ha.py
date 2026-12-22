"""Home Assistant websocket client: entity states for ha_state rules and the entity picker.

Read-only. Connects, authenticates with a long-lived token, loads `get_states` (the
picker's cache) and `get_config` (home), then `subscribe_entities` for the entities the
rules and cards reference and applies HA's compressed add/change/remove updates, state
and attributes both. While disconnected every entity is
unknown, so no ha_state rule matches. Reconnects with exponential backoff on the
injected clock. The token is never logged.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import traceback
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from itertools import islice
from types import MappingProxyType
from typing import Any, NamedTuple, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

from director.clock import Clock
from director.redact import redact_urls
from director.rules import MAX_EVENT_TYPE_LENGTH

_LOGGER = logging.getLogger(__name__)

BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 60.0
HEALTHY_AFTER_S = 60.0  # a connection up this long starts the backoff over
PICKER_REFRESH_S = 30.0
REFRESH_TIMEOUT_S = 5.0
HISTORY_TIMEOUT_S = 15.0
SERVICE_TIMEOUT_S = 15.0
# The only service calls the director makes, both reads: HA answers with data and changes nothing.
READ_ONLY_SERVICES = frozenset({("calendar", "get_events")})
SEARCH_LIMIT = 50
MAX_ATTRIBUTE_NAMES = 64
MAX_EVENT_TYPES_LISTED = 64
MAX_OPTIONS_LISTED = 32
MAX_OPTION_LENGTH = 64
ATTRIBUTE_NAME_RE = re.compile(r"[a-z0-9_]{1,64}")

CONNECTED = "connected"
DISCONNECTED = "disconnected"
UNCONFIGURED = "unconfigured"


class Entity(NamedTuple):
    entity_id: str
    name: str
    state: str
    # Names (never values) a card field can read, sorted; see rules.AttributeName.
    attributes: tuple[str, ...] = ()
    # The `event_types` an event.* entity can fire (its attribute's values), for the pop-up rule's type picker.
    event_types: tuple[str, ...] | None = None
    # The states an enum sensor or select can take (its `options` attribute), to narrow a recipe's presets.
    options: tuple[str, ...] | None = None


class EntityData(NamedTuple):
    """A tracked entity's state and attributes. `attributes` is read-only. `last_changed` is when the state last
    changed (HA's `lc`, not `lu`: attribute updates leave it alone); None when HA didn't say."""

    state: str
    attributes: Mapping[str, Any]
    last_changed: datetime | None = None


def _entity_data(state: str, attributes: Mapping[str, Any], last_changed: datetime | None = None) -> EntityData:
    return EntityData(state, MappingProxyType(dict(attributes)), last_changed)


class HistoryRecord(NamedTuple):
    """One recorded state of an entity: when it was written, its state and attributes."""

    at: datetime
    state: str
    attributes: Mapping[str, Any]


def _instant(raw: object) -> datetime | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        return None
    try:
        return datetime.fromtimestamp(raw, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def parse_history(raw: object) -> dict[str, tuple[HistoryRecord, ...]]:
    """HA's compressed `history/history_during_period` result as time-ordered records.

    A row is {s: state, a: attributes, lu: last_updated, lc: last_changed} (epoch seconds);
    `lu` wins, `lc` is the fallback. A row without `a` repeats the previous row's attributes.
    Malformed rows and entities are dropped.
    """
    if not isinstance(raw, dict):
        return {}
    parsed: dict[str, tuple[HistoryRecord, ...]] = {}
    for entity_id, rows in raw.items():
        if not isinstance(entity_id, str) or not isinstance(rows, list):
            continue
        records: list[HistoryRecord] = []
        attrs: Mapping[str, Any] = MappingProxyType({})
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("s"), str):
                continue
            moment = _instant(row.get("lu", row.get("lc")))
            if moment is None:
                continue
            if isinstance(row.get("a"), dict):
                attrs = MappingProxyType(dict(row["a"]))
            records.append(HistoryRecord(moment, row["s"], attrs))
        parsed[entity_id] = tuple(sorted(records, key=lambda r: r.at))
    return parsed


Listener = Callable[[], None]
# (entity_id, state before the change or None if unseen, state after): only live changes, never snapshots.
EntityChanged = Callable[[str, "EntityData | None", EntityData], None]
Home = tuple[float, float]


class HaUnavailable(Exception):
    """No entity list to serve: HA is unconfigured or has never answered get_states."""


class _Closed(Exception):
    pass


class _Refused(Exception):
    """HA answered a command with success: false."""


class WsLike(Protocol):
    closed: bool

    async def send_json(self, data: Any) -> None: ...

    async def receive(self) -> aiohttp.WSMessage: ...

    async def close(self) -> Any: ...


Connect = Callable[[str], Awaitable[WsLike]]


class HaStates(Protocol):
    """What the runner and API read: current states, link status and the entity picker."""

    @property
    def connected(self) -> bool: ...

    @property
    def status(self) -> str: ...

    def states(self) -> Mapping[str, str]: ...

    def entity(self, entity_id: str) -> EntityData | None: ...

    @property
    def home(self) -> Home | None: ...

    @property
    def home_time_zone(self) -> str | None: ...

    def add_listener(self, listener: Listener) -> Callable[[], None]: ...

    def set_entities(self, entity_ids: Iterable[str]) -> None: ...

    async def search(self, query: str, limit: int = SEARCH_LIMIT, domain: str | None = None) -> list[Entity]: ...

    async def run(self) -> None: ...


class HaHistory(Protocol):
    """Recorded history, read on demand (kept apart from HaStates, which is live state)."""

    async def history(self, entity_ids: Sequence[str], start: datetime, end: datetime, *,
                      attributes: bool, timeout: float = HISTORY_TIMEOUT_S) -> dict[str, tuple[HistoryRecord, ...]]: ...


class HaServices(Protocol):
    """Read-only service calls that return data (calendar.get_events); anything else is refused."""

    async def call_service(self, domain: str, service: str, data: Mapping[str, Any] | None = None,
                           target: Mapping[str, Any] | None = None, *, timeout: float = SERVICE_TIMEOUT_S) -> Any: ...


class HaService(HaStates, HaHistory, HaServices, Protocol):
    """Everything the director asks of Home Assistant: live state, the picker, recorded history and reads."""


class NullHa:
    """Stands in when `ha` is absent from the config: never connected, nothing matches."""

    connected = False
    status = UNCONFIGURED
    home = None
    home_time_zone = None

    def states(self) -> Mapping[str, str]:
        return {}

    def entity(self, entity_id: str) -> EntityData | None:
        return None

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        return lambda: None

    def set_entities(self, entity_ids: Iterable[str]) -> None:
        pass

    async def search(self, query: str, limit: int = SEARCH_LIMIT, domain: str | None = None) -> list[Entity]:
        raise HaUnavailable("Home Assistant is not configured")

    async def history(self, entity_ids: Sequence[str], start: datetime, end: datetime, *,
                      attributes: bool, timeout: float = HISTORY_TIMEOUT_S) -> dict[str, tuple[HistoryRecord, ...]]:
        raise HaUnavailable("Home Assistant is not configured")

    async def call_service(self, domain: str, service: str, data: Mapping[str, Any] | None = None,
                           target: Mapping[str, Any] | None = None, *, timeout: float = SERVICE_TIMEOUT_S) -> Any:
        raise HaUnavailable("Home Assistant is not configured")

    async def run(self) -> None:
        """Nothing to connect to."""


def _entity(raw: object) -> Entity | None:
    if not isinstance(raw, dict):
        return None
    entity_id, value = raw.get("entity_id"), raw.get("state")
    if not isinstance(entity_id, str) or not isinstance(value, str):
        return None
    attrs = raw.get("attributes")
    attrs = attrs if isinstance(attrs, dict) else {}
    name = attrs.get("friendly_name")
    return Entity(entity_id, name if isinstance(name, str) and name else entity_id, value, _attribute_names(attrs),
                  _event_types(entity_id, attrs), _options(attrs))


def _event_types(entity_id: str, attrs: Mapping[str, Any]) -> tuple[str, ...] | None:
    """An event entity's declared types: the strings a trigger could hold, at most MAX_EVENT_TYPES_LISTED of them."""
    raw = attrs.get("event_types")
    if not entity_id.startswith("event.") or not isinstance(raw, list):
        return None
    usable = (t for t in raw if isinstance(t, str) and 0 < len(t) <= MAX_EVENT_TYPE_LENGTH)
    return tuple(islice(usable, MAX_EVENT_TYPES_LISTED))


def _options(attrs: Mapping[str, Any]) -> tuple[str, ...] | None:
    """An entity's declared states: its `options` list's usable strings, at most MAX_OPTIONS_LISTED of them."""
    raw = attrs.get("options")
    if not isinstance(raw, list):
        return None
    usable = tuple(islice((o for o in raw if isinstance(o, str) and 0 < len(o) <= MAX_OPTION_LENGTH),
                          MAX_OPTIONS_LISTED))
    return usable or None


def _attribute_names(attrs: Mapping[str, Any]) -> tuple[str, ...]:
    names = sorted(k for k in attrs if isinstance(k, str) and ATTRIBUTE_NAME_RE.fullmatch(k))
    return tuple(names[:MAX_ATTRIBUTE_NAMES])


def _home(raw: object) -> Home | None:
    """(lat, lon) from a get_config result, or None if it has no usable location."""
    if not isinstance(raw, dict):
        return None
    lat, lon = raw.get("latitude"), raw.get("longitude")
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (lat, lon))
    if not ok or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return float(lat), float(lon)


def _home_zone(raw: object) -> str | None:
    """HA's `time_zone` from a get_config result, if it is an IANA zone this machine knows."""
    zone = raw.get("time_zone") if isinstance(raw, dict) else None
    if not isinstance(zone, str) or not zone:
        return None
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None
    return zone


class HaClient:
    def __init__(
        self,
        url: str,
        token: str,
        connect: Connect,
        clock: Clock,
        on_change: Callable[[], None],
        picker_refresh_s: float = PICKER_REFRESH_S,
        on_entity_change: EntityChanged = lambda _entity_id, _before, _after: None,
    ) -> None:
        self._url = url
        self._token = token
        self._connect = connect
        self._clock = clock
        self._on_change = on_change
        self._on_entity_change = on_entity_change
        self._picker_refresh_s = picker_refresh_s
        self._entities: frozenset[str] = frozenset()
        self._data: dict[str, EntityData] = {}
        self._home: Home | None = None
        self._home_zone: str | None = None
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._catalog: tuple[Entity, ...] | None = None
        self._catalog_at = 0.0
        self._ws: WsLike | None = None
        self._connected = False
        self._connected_at: float | None = None  # when this connection got its data
        self._next_id = 1
        self._pending: dict[int, asyncio.Future] = {}
        self._subscription: int | None = None
        self._subscribe_lock = asyncio.Lock()
        self._delay = BACKOFF_START_S
        self._tasks: set[asyncio.Task] = set()

    # ---- read side ----------------------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def status(self) -> str:
        return CONNECTED if self._connected else DISCONNECTED

    @property
    def entities(self) -> frozenset[str]:
        """The entity ids currently tracked."""
        return self._entities

    def states(self) -> Mapping[str, str]:
        return {k: v.state for k, v in self._data.items()} if self._connected else {}

    def entity(self, entity_id: str) -> EntityData | None:
        """A tracked entity's state and attributes; None if untracked, unknown or disconnected."""
        return self._data.get(entity_id) if self._connected else None

    @property
    def home(self) -> Home | None:
        """HA's configured home location from get_config, or None."""
        return self._home

    @property
    def home_time_zone(self) -> str | None:
        """HA's configured time zone from get_config, or None when it has none we can use."""
        return self._home_zone

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` on connect, disconnect and any tracked state or attribute change.

        Returns a function that removes it. Unlike `on_change`, attribute-only changes count.
        """
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def _notify(self) -> None:
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stall the websocket reader
                _LOGGER.exception("Home Assistant listener failed")

    async def search(self, query: str, limit: int = SEARCH_LIMIT, domain: str | None = None) -> list[Entity]:
        """Case-insensitive substring match on entity_id or name, from a get_states cache ≤ 30 s old.
        `domain` keeps only that domain's entities, before the limit applies."""
        if self._connected and self._clock.monotonic() - self._catalog_at >= self._picker_refresh_s:
            await self._refresh_catalog()
        if self._catalog is None:
            raise HaUnavailable("Home Assistant has not sent its entity list yet")
        needle = query.strip().lower()
        prefix = None if domain is None else domain + "."
        hits = (e for e in self._catalog
                if (prefix is None or e.entity_id.startswith(prefix))
                and (needle in e.entity_id.lower() or needle in e.name.lower()))
        return sorted(hits, key=lambda e: e.entity_id)[:max(0, limit)]

    async def history(self, entity_ids: Sequence[str], start: datetime, end: datetime, *,
                      attributes: bool, timeout: float = HISTORY_TIMEOUT_S) -> dict[str, tuple[HistoryRecord, ...]]:
        """Recorded states of `entity_ids` in [start, end], with each entity's state at `start` first.

        `attributes=False` asks HA for states only. Every change counts, attribute-only ones too.
        Raises HaUnavailable when disconnected, refused, dropped mid-call or slower than `timeout`.
        """
        if not self._connected:
            raise HaUnavailable("Home Assistant isn't connected")
        payload = {"type": "history/history_during_period", "entity_ids": list(entity_ids),
                   "start_time": start.isoformat(), "end_time": end.isoformat(),
                   "include_start_time_state": True, "significant_changes_only": False,
                   "minimal_response": not attributes, "no_attributes": not attributes}
        raw = await self._bounded_call(payload, timeout, slow="Home Assistant took too long to return its history",
                                       refused="Home Assistant refused the history request",
                                       dropped="Home Assistant disconnected while reading its history")
        return parse_history(raw)

    async def call_service(self, domain: str, service: str, data: Mapping[str, Any] | None = None,
                           target: Mapping[str, Any] | None = None, *,
                           timeout: float = SERVICE_TIMEOUT_S) -> Any:
        """The `response` of a read-only service call (see READ_ONLY_SERVICES); anything else is refused unsent.

        Raises HaUnavailable when the service isn't allowed, HA is disconnected, refuses, drops mid-call or is
        slower than `timeout`.
        """
        if (domain, service) not in READ_ONLY_SERVICES:
            raise HaUnavailable(f"The {domain}.{service} service is not allowed")
        if not self._connected:
            raise HaUnavailable("Home Assistant isn't connected")
        payload = {"type": "call_service", "domain": domain, "service": service, "return_response": True,
                   "service_data": dict(data or {}), "target": dict(target or {})}
        what = f"{domain}.{service}"
        raw = await self._bounded_call(payload, timeout, slow=f"Home Assistant took too long to answer {what}",
                                       refused=f"Home Assistant refused {what}",
                                       dropped=f"Home Assistant disconnected during {what}")
        return raw.get("response") if isinstance(raw, dict) else None

    async def _bounded_call(self, payload: dict, timeout: float, *, slow: str, refused: str, dropped: str) -> Any:
        """`_call`, raced against `timeout` on the injected clock; every failure becomes HaUnavailable."""
        call = asyncio.create_task(self._call(payload))
        timer = asyncio.create_task(self._clock.sleep(timeout))
        try:
            await asyncio.wait({call, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            if not call.done():  # timed out, or the caller was cancelled
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)
        if call.cancelled():
            raise HaUnavailable(slow)
        try:
            return call.result()
        except _Refused:
            raise HaUnavailable(refused) from None
        except (_Closed, aiohttp.ClientError, OSError):
            raise HaUnavailable(dropped) from None

    def set_entities(self, entity_ids: Iterable[str]) -> None:
        """Track exactly these entities; resubscribes now if connected and the set changed."""
        wanted = frozenset(entity_ids)
        if wanted == self._entities:
            return
        self._entities = wanted
        if self._connected:
            self._spawn(self._resubscribe())

    # ---- connection loop ----------------------------------------------------------------------

    async def run(self) -> None:
        """Connect, serve, reconnect with backoff; runs until cancelled."""
        try:
            while True:
                self._connected_at = None
                try:
                    await self._connection()
                except Exception as exc:  # noqa: BLE001 - e.g. a malformed payload: reconnect anyway
                    trace = redact_urls("".join(traceback.format_exception(exc)))
                    _LOGGER.error("Home Assistant connection failed unexpectedly\n%s", trace)
                if self._was_healthy():
                    self._delay = BACKOFF_START_S
                delay = self._delay
                self._delay = min(self._delay * 2, BACKOFF_MAX_S)
                _LOGGER.info("Home Assistant reconnect in %.0f s", delay)
                await self._clock.sleep(delay)
        finally:
            for task in self._tasks:
                task.cancel()

    def _was_healthy(self) -> bool:
        """Whether the connection just ended stayed up long enough to start the backoff over. Auth alone
        is not enough: a payload that breaks every session would then retry about every second."""
        return self._connected_at is not None and self._clock.monotonic() - self._connected_at >= HEALTHY_AFTER_S

    async def _connection(self) -> None:
        try:
            ws = await self._connect(self._url)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as exc:
            _LOGGER.warning("cannot reach Home Assistant at %s: %s", redact_urls(self._url),
                            type(exc).__name__)
            return
        self._ws = ws
        reader: asyncio.Task | None = None
        try:
            if not await self._authenticate(ws):
                return
            reader = asyncio.create_task(self._read(ws))
            await self._initial_load()
            await reader
        except (_Closed, aiohttp.ClientError, OSError) as exc:
            _LOGGER.warning("Home Assistant connection lost (%s)", type(exc).__name__)
        finally:
            if reader is not None:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            await self._disconnected(ws)

    async def _authenticate(self, ws: WsLike) -> bool:
        hello = await self._receive(ws)
        if not isinstance(hello, dict) or hello.get("type") != "auth_required":
            _LOGGER.warning("Home Assistant did not ask for auth; disconnecting")
            return False
        await ws.send_json({"type": "auth", "access_token": self._token})
        reply = await self._receive(ws)
        kind = reply.get("type") if isinstance(reply, dict) else None
        if kind == "auth_ok":
            return True
        if kind == "auth_invalid":
            _LOGGER.error("Home Assistant rejected the access token; retrying every %.0f s", BACKOFF_MAX_S)
            self._delay = BACKOFF_MAX_S
        else:
            _LOGGER.warning("unexpected Home Assistant auth reply; disconnecting")
        return False

    async def _initial_load(self) -> None:
        raw_states: object = None
        try:
            raw_states = await self._call({"type": "get_states"})
            self._set_catalog(raw_states)
        except _Refused:
            pass  # the picker stays on its old list; rules still get states from the subscription
        try:
            config = await self._call({"type": "get_config"})
            self._home, self._home_zone = _home(config), _home_zone(config)
        except _Refused:
            self._home, self._home_zone = None, None
        self._data = self._seed(raw_states)
        await self._resubscribe()
        self._connected = True
        self._connected_at = self._clock.monotonic()
        _LOGGER.info("connected to Home Assistant (%d entities)", len(self._catalog or ()))
        self._on_change()
        self._notify()

    def _seed(self, raw_states: object) -> dict[str, EntityData]:
        """Tracked entities' state and attributes from a get_states result."""
        if not isinstance(raw_states, list):
            return {}
        seeded = {}
        for raw in raw_states:
            entity = _entity(raw)
            if entity is not None and entity.entity_id in self._entities:
                attrs = raw.get("attributes")
                seeded[entity.entity_id] = _entity_data(entity.state, attrs if isinstance(attrs, dict) else {})
        return seeded

    async def _disconnected(self, ws: WsLike) -> None:
        was_connected = self._connected
        self._connected, self._ws, self._subscription = False, None, None
        self._data = {}
        self._fail_pending()
        if not ws.closed:
            await ws.close()
        if was_connected:
            self._on_change()
            self._notify()

    # ---- protocol -----------------------------------------------------------------------------

    @staticmethod
    async def _receive(ws: WsLike) -> Any:
        msg = await ws.receive()
        if msg.type != aiohttp.WSMsgType.TEXT:
            raise _Closed()
        try:
            return msg.json()
        except ValueError:
            return None

    async def _read(self, ws: WsLike) -> None:
        try:
            while True:
                payload = await self._receive(ws)
                if isinstance(payload, dict):
                    self._dispatch(payload)
                else:
                    _LOGGER.debug("ignoring a non-object Home Assistant message")
        finally:
            # Nothing else will answer the calls in flight (e.g. the initial load's get_states).
            self._fail_pending()

    def _fail_pending(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(_Closed())
        self._pending.clear()

    def _dispatch(self, msg: dict) -> None:
        msg_id, kind = msg.get("id"), msg.get("type")
        if kind == "result":
            fut = self._pending.pop(msg_id, None) if isinstance(msg_id, int) else None
            if fut is not None and not fut.done():
                fut.set_result(msg)
        elif kind == "event" and msg_id == self._subscription and msg_id is not None:
            event = msg.get("event")
            if not isinstance(event, dict):
                return
            before = self._data
            self._data = self._apply(before, event)
            if self._states_of(self._data) != self._states_of(before):
                self._on_change()
            if self._data != before:
                self._notify()
            self._notify_entity_changes(before, self._data, event.get("c"))
        else:
            _LOGGER.debug("ignoring Home Assistant message of type %r", kind if isinstance(kind, str) else None)

    def _notify_entity_changes(self, before: Mapping[str, EntityData], after: Mapping[str, EntityData],
                               changed: object) -> None:
        """Report each live state change (a `c` diff that moved an entity's state). Snapshots (`a`, the connect
        seed) and removals are not changes: a rule must never fire on what was already true."""
        if not isinstance(changed, dict):
            return
        for entity_id in changed:
            old, new = before.get(entity_id), after.get(entity_id)
            if new is None or (old is not None and old.state == new.state):
                continue
            try:
                self._on_entity_change(entity_id, old, new)
            except Exception:
                _LOGGER.exception("entity change callback failed for %s", entity_id)

    @staticmethod
    def _states_of(data: Mapping[str, EntityData]) -> dict[str, str]:
        return {k: v.state for k, v in data.items()}

    def _apply(self, data: dict[str, EntityData], event: dict) -> dict[str, EntityData]:
        """A new data map with a compressed subscribe_entities update applied.

        `a` adds full entities ({s, a}); `c` diffs them: `"+"` sets the state and/or merges
        attributes, `"-".a` lists removed attribute keys; `r` drops entities.
        """
        result = dict(data)
        added = event.get("a")
        if isinstance(added, dict):
            for entity_id, full in added.items():
                if self._tracked(entity_id) and isinstance(full, dict) and isinstance(full.get("s"), str):
                    attrs = full.get("a")
                    result[entity_id] = _entity_data(full["s"], attrs if isinstance(attrs, dict) else {},
                                                     _instant(full.get("lc")))
        changed = event.get("c")
        if isinstance(changed, dict):
            for entity_id, diff in changed.items():
                if self._tracked(entity_id) and isinstance(diff, dict):
                    merged = _merge(result.get(entity_id), diff)
                    if merged is not None:
                        result[entity_id] = merged
        removed = event.get("r")
        if isinstance(removed, list):
            for entity_id in removed:
                if isinstance(entity_id, str):
                    result.pop(entity_id, None)
        return result

    def _tracked(self, entity_id: object) -> bool:
        return isinstance(entity_id, str) and entity_id in self._entities

    async def _call(self, payload: dict) -> Any:
        """Send a command and wait for its result.

        Raises _Closed if the connection drops first and _Refused if HA answers success: false.
        """
        ws = self._ws
        if ws is None:
            raise _Closed()
        msg_id, self._next_id = self._next_id, self._next_id + 1
        fut = asyncio.get_running_loop().create_future()
        self._pending[msg_id] = fut
        await ws.send_json({**payload, "id": msg_id})
        reply = await fut
        if not reply.get("success"):
            _LOGGER.warning("Home Assistant refused %s", payload.get("type"))
            raise _Refused(payload.get("type"))
        return reply.get("result")

    def _set_catalog(self, raw: object) -> None:
        if isinstance(raw, list):
            self._catalog = tuple(e for e in map(_entity, raw) if e is not None)
            self._catalog_at = self._clock.monotonic()

    async def _resubscribe(self) -> None:
        async with self._subscribe_lock:
            if self._ws is None:
                return
            old, self._subscription = self._subscription, None
            if old is not None:
                await self._call({"type": "unsubscribe_events", "subscription": old})
            wanted = sorted(self._entities)
            self._data = {k: v for k, v in self._data.items() if k in self._entities}
            if not wanted:
                return
            msg_id = self._next_id
            self._subscription = msg_id  # set before sending: the initial event follows the result at once
            try:
                await self._call({"type": "subscribe_entities", "entity_ids": wanted})
            except _Refused:
                self._subscription = None

    async def _refresh_catalog(self) -> None:
        call = asyncio.create_task(self._call({"type": "get_states"}))
        timer = asyncio.create_task(self._clock.sleep(REFRESH_TIMEOUT_S))
        try:
            await asyncio.wait({call, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
        if call.done() and not call.cancelled() and call.exception() is None:
            self._set_catalog(call.result())
            return
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        self._catalog_at = self._clock.monotonic()  # don't retry on every keystroke
        _LOGGER.warning("Home Assistant entity list refresh failed; serving the cached list")

    def _spawn(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None and \
                not isinstance(task.exception(), (_Closed, _Refused)):
            _LOGGER.warning("Home Assistant resubscribe failed: %s", type(task.exception()).__name__)


def _merge(current: EntityData | None, diff: dict) -> EntityData | None:
    """Apply one entity's change diff; None if there is nothing to apply it to."""
    plus, minus = diff.get("+"), diff.get("-")
    plus = plus if isinstance(plus, dict) else {}
    state = plus.get("s") if isinstance(plus.get("s"), str) else None
    if current is None and state is None:
        return None  # an attribute diff for an entity we never saw in full
    attrs = dict(current.attributes) if current is not None else {}
    if isinstance(plus.get("a"), dict):
        attrs.update(plus["a"])
    gone = minus.get("a") if isinstance(minus, dict) else None
    if isinstance(gone, list):
        for key in gone:
            if isinstance(key, str):
                attrs.pop(key, None)
    moved = _instant(plus.get("lc"))
    last_changed = moved if moved is not None else (current.last_changed if current is not None else None)
    return _entity_data(state if state is not None else current.state, attrs, last_changed)
