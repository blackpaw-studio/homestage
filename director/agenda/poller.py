"""The `agenda.today` virtual entity: today's calendar events, polled while an agenda rule or activity wants them.

The state is the count of events that haven't ended (computed when read, so it falls as time passes) and the
`events` attribute lists the whole local day, all-day first, as `events.to_attr` dicts. The poller wakes at the
next event end and at local midnight as well as on its poll interval, so listeners hear every change of the count.
A failed fetch keeps the last good list for STALE_S, then the entity reads as an empty day. The data is one
immutable snapshot swapped by reference, so a render on another thread never sees a half-written list.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from types import MappingProxyType

from director.activities.model import AGENDA_TODAY
from director.agenda.events import Event, day_bounds, next_end, parse, to_attr, unended
from director.clock import Clock
from director.ha import EntityData, HaUnavailable

_LOGGER = logging.getLogger(__name__)

POLL_S = 300.0
STALE_S = 900.0

Listener = Callable[[], None]
# (calendar entity ids, local day start, local day end) -> HA's get_events response. Raises HaUnavailable.
Fetch = Callable[[Sequence[str], datetime, datetime], Awaitable[object]]
CalendarState = Callable[[str], EntityData | None]


@dataclass(frozen=True)
class _Snapshot:
    events: tuple[Event, ...]
    day: date  # the local day they are for
    calendars: tuple[str, ...]  # the calendars they came from
    at: float  # the clock's monotonic time of the fetch that brought it


class AgendaPoller:
    def __init__(self, fetch: Fetch, clock: Clock, zone: tzinfo | Callable[[], tzinfo],
                 calendars: Callable[[], tuple[str, ...]], wanted: Callable[[], bool],
                 calendar_state: CalendarState) -> None:
        self._fetch = fetch
        self._clock = clock
        self._zone = zone if callable(zone) else (lambda: zone)
        self._calendars = calendars
        self._wanted = wanted
        self._calendar_state = calendar_state
        self._snapshot: _Snapshot | None = None
        self._announced: tuple | None = None  # what listeners last heard
        self._seen: tuple = ()  # the listed calendars' states when the snapshot was fetched
        self._failing = False
        self._missing: frozenset[str] = frozenset()  # calendars already logged as missing this streak
        self._fetch_errors: Mapping[str, str] = MappingProxyType({})  # by calendar, from the last fetch
        self._was_down = False  # none of the listed calendars was known at HA's last report
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._wake = asyncio.Event()

    def entity(self, entity_id: str) -> EntityData | None:
        """Today's events, None before the first fetch and while the list belongs to other calendars."""
        snapshot = self._snapshot
        if entity_id != AGENDA_TODAY or snapshot is None or snapshot.calendars != self._calendars():
            return None
        events = self._current(snapshot)
        return EntityData(str(len(unended(events, self._clock.now()))),
                          MappingProxyType({"events": [to_attr(e) for e in events]}))

    def errors(self) -> Mapping[str, str]:
        """Why each listed calendar couldn't be loaded; empty when all are fine."""
        failed = self._fetch_errors
        return {c: "not found" if self._calendar_state(c) is None else failed[c]
                for c in self._calendars() if self._calendar_state(c) is None or c in failed}

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when `entity()` would answer differently. Returns a function that removes it."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Look again now: what is wanted, or which calendars, may have changed."""
        self._wake.set()

    def ha_changed(self) -> None:
        """HA reported a change somewhere: refetch if a listed calendar's state or attributes differ, or if HA is
        back after being away and the last fetch failed."""
        calendars = self._calendars()
        down = bool(calendars) and all(self._calendar_state(c) is None for c in calendars)
        reconnected, self._was_down = self._was_down and not down, down
        if reconnected and self._fetch_errors:
            self.wake()
        elif self._snapshot is not None and self._signature() != self._seen:
            self.wake()

    async def run(self) -> None:
        while True:
            # Cleared before the poll reads state, so a wake from here on (mid-fetch included) makes the next pause
            # return at once; one from before it is covered by this poll.
            self._wake.clear()
            if self._wanted():
                await self._poll()
            else:
                self._fetch_errors = MappingProxyType({})
            self._announce()
            await self._pause()

    def _local(self) -> tzinfo:
        return self._zone()

    def _today(self) -> date:
        return self._clock.now().astimezone(self._local()).date()

    def _current(self, snapshot: _Snapshot) -> tuple[Event, ...]:
        """The snapshot's events, or none once they are for another day or older than STALE_S."""
        stale = self._clock.monotonic() - snapshot.at >= STALE_S
        return () if stale or snapshot.day != self._today() else snapshot.events

    def _signature(self) -> tuple:
        def known(entity_id: str) -> tuple:
            data = self._calendar_state(entity_id)
            if data is None:
                return (entity_id, None)
            return (entity_id, data.state, tuple(sorted((str(k), str(v)) for k, v in data.attributes.items())))

        return tuple(known(c) for c in self._calendars())

    async def _pause(self) -> None:
        """Wait for the poll interval, the next event end or local midnight, or a wake: whichever is first."""
        woken = asyncio.create_task(self._wake.wait())
        timer = asyncio.create_task(self._clock.sleep(self._sleep_s()))
        try:
            await asyncio.wait({woken, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (woken, timer):
                task.cancel()
            await asyncio.gather(woken, timer, return_exceptions=True)

    def _sleep_s(self) -> float:
        now = self._clock.now()
        _, midnight = day_bounds(self._today(), self._local())
        snapshot = self._snapshot
        ends = () if snapshot is None else (next_end(self._current(snapshot), now),)
        edges = (e for e in (midnight, *ends) if e is not None)
        until = [(e - now).total_seconds() for e in edges]
        if snapshot is not None:  # the last good list turning stale changes what is announced, so wake for it too
            stale_in = snapshot.at + STALE_S - self._clock.monotonic()
            if stale_in > 0:  # once stale it is no longer an edge
                until.append(stale_in)
        return max(0.0, min(POLL_S, *until))

    async def _poll(self) -> None:
        calendars = self._calendars()
        known = tuple(c for c in calendars if self._calendar_state(c) is not None)
        self._log_missing(calendars, known)
        if not known:  # HA hasn't told us about any of them (yet): like a failed fetch, keep what we have
            return
        day = self._today()
        start, end = day_bounds(day, self._local())
        # Seen before the fetch, whatever its outcome: a refused fetch must not be retried by every later HA push of the
        # same state (the next poll retries it).
        self._seen = self._signature()
        response, refused = await self._fetch_each(known, start, end)
        if refused:
            if not self._failing:
                _LOGGER.warning("Calendar fetch failed: %s", "; ".join(sorted(set(refused.values()))))
            self._failing = True
        if len(refused) == len(known):  # nothing answered: keep the last good list
            self._fetch_errors = MappingProxyType(refused)
            return
        if not refused:
            if self._failing:
                _LOGGER.info("Calendar fetch recovered")
            self._failing = False
        self._fetch_errors = MappingProxyType({**self._unanswered(known, response), **refused})
        self._snapshot = _Snapshot(parse(response, self._local(), day), day, calendars, self._clock.monotonic())

    async def _fetch_each(self, known: tuple[str, ...], start: datetime,
                          end: datetime) -> tuple[object, dict[str, str]]:
        """One call for all of them; if HA refuses it, one each, so only the calendar at fault is blamed.
        Returns the response and why each refused calendar failed."""
        try:
            return await self._fetch(known, start, end), {}
        except HaUnavailable as exc:
            if len(known) == 1:
                return {}, {known[0]: str(exc)}
        replies = await asyncio.gather(*(self._fetch((c,), start, end) for c in known), return_exceptions=True)
        merged: dict = {}
        refused: dict[str, str] = {}
        for calendar, reply in zip(known, replies):
            if isinstance(reply, HaUnavailable):
                refused[calendar] = str(reply)
            elif isinstance(reply, BaseException):
                raise reply
            elif isinstance(reply, Mapping):
                merged.update(reply)
        return merged, refused

    def _unanswered(self, known: tuple[str, ...], response: object) -> dict[str, str]:
        """The calendars a successful call still said nothing useful about."""
        answered = response if isinstance(response, Mapping) else {}
        unavailable = {c for c in known
                       if (data := self._calendar_state(c)) is not None and data.state == "unavailable"}
        return {c: "unavailable" if c in unavailable else "no events returned"
                for c in known if c in unavailable or c not in answered}

    def _log_missing(self, calendars: tuple[str, ...], known: tuple[str, ...]) -> None:
        missing = frozenset(calendars) - frozenset(known)
        for entity_id in sorted(missing - self._missing):
            _LOGGER.warning("Calendar %s is not in Home Assistant; skipping it", entity_id)
        self._missing = missing

    def _announce(self) -> None:
        """Tell the listeners when what `entity()` would answer has changed since they last heard."""
        data = self.entity(AGENDA_TODAY)
        current = None if data is None else (data.state, tuple(map(repr, data.attributes["events"])))
        if current == self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("Agenda listener failed")
