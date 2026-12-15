"""The `nws.alerts` virtual entity: active NWS alerts for the home point, polled while an activity wants them.

The state is the alert count and the `alerts` attribute is the normalized list, so it reads like any other entity
to the activity board. A failed poll keeps the last good data for STALE_S, then the entity is unavailable (None).
Retry stays on the normal cadence. The data is one immutable snapshot swapped by reference, so a render on
another thread never sees a half-written list.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from director.activities.model import NWS_ALERTS
from director.clock import Clock
from director.ha import EntityData
from director.config import LocationConfig
from director.location import LocationSource
from director.nws.fetch import NwsFetch, NwsFetchFailed, alerts_url, coverage, points_url
from director.nws.parse import NwsParseError, parse_alerts

_LOGGER = logging.getLogger(__name__)

POLL_S = 120.0
STALE_S = 600.0

Listener = Callable[[], None]


@dataclass(frozen=True)
class _Snapshot:
    alerts: tuple[dict, ...]
    at: float  # the clock's monotonic time of the poll that brought it


class NwsAlerts:
    def __init__(self, fetch: NwsFetch, clock: Clock, location: LocationSource, wanted: Callable[[], bool]) -> None:
        self._fetch = fetch
        self._clock = clock
        self._location = location
        self._generation = 0  # bumped on a location change, so a poll in flight across it is discarded
        self._wanted = wanted
        self._snapshot: _Snapshot | None = None
        self._announced: tuple[dict, ...] | None = None  # the alerts listeners last heard; None for unavailable
        self._failing = False
        self._covered: bool | None = None  # whether the NWS covers the home point; None until a check answers
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._wake = asyncio.Event()

    @property
    def covered(self) -> bool | None:
        """Whether the NWS covers the home point: None until asked (it is only asked while the alerts are wanted)
        or when the last check failed."""
        return self._covered

    def entity(self, entity_id: str) -> EntityData | None:
        """The alerts, or None before the first poll and once the data is older than STALE_S."""
        snapshot = self._snapshot
        if entity_id != NWS_ALERTS or snapshot is None or self._clock.monotonic() - snapshot.at >= STALE_S:
            return None
        return EntityData(str(len(snapshot.alerts)),
                          MappingProxyType({"alerts": [dict(a) for a in snapshot.alerts]}))

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when the alerts change or go stale. Returns a function that removes it."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Look again now: the set of activities wanting the alerts may have changed."""
        self._wake.set()

    def location_changed(self) -> None:
        """The home moved: forget the old place's alerts now, and poll the new point."""
        self._generation += 1
        self._snapshot = None
        self._failing = False
        self._covered = None
        self._announce()
        self.wake()

    async def run(self) -> None:
        while True:
            if self._wanted():
                await self._poll()
            self._announce()
            await self._pause()

    async def _pause(self) -> None:
        """Wait one poll interval, or less when woken."""
        woken = asyncio.create_task(self._wake.wait())
        timer = asyncio.create_task(self._clock.sleep(POLL_S))
        try:
            await asyncio.wait({woken, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (woken, timer):
                task.cancel()
            await asyncio.gather(woken, timer, return_exceptions=True)
        self._wake.clear()

    async def _check_coverage(self, generation: int, where: LocationConfig) -> None:
        """Ask once per location whether the NWS covers it. A failed check leaves it unknown, to ask again."""
        try:
            reply = await self._fetch(points_url(where.lat, where.lon))
        except NwsFetchFailed as exc:
            _LOGGER.debug("NWS coverage check failed: %s", exc)
            return
        if generation == self._generation:
            self._covered = coverage(reply.status)

    async def _poll(self) -> None:
        generation = self._generation
        where = self._location()
        if self._covered is None:
            await self._check_coverage(generation, where)
            if generation != self._generation:
                return
        if self._covered is False:
            return  # outside the NWS's area: there is nothing to ask
        try:
            reply = await self._fetch(alerts_url(where.lat, where.lon))
            if reply.status != 200:
                raise NwsFetchFailed(f"HTTP {reply.status}")
            alerts = parse_alerts(reply.body)
        except (NwsFetchFailed, NwsParseError) as exc:
            if generation != self._generation:
                return
            if not self._failing:
                _LOGGER.warning("NWS alerts poll failed: %s", exc)
            self._failing = True
            return
        if generation != self._generation:
            return  # the location changed while this was in flight: these are the old place's alerts
        if self._failing:
            _LOGGER.info("NWS alerts poll recovered")
        self._failing = False
        self._snapshot = _Snapshot(alerts, self._clock.monotonic())

    def _announce(self) -> None:
        """Tell the listeners when what `entity()` would answer has changed since they last heard."""
        snapshot = self._snapshot
        current = None if snapshot is None or self.entity(NWS_ALERTS) is None else snapshot.alerts
        if current == self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("NWS alerts listener failed")
