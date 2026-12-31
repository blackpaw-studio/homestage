"""A weather report served as a virtual entity: `briefing.forecast` and `briefing.air_quality`, each with its own
poller, so one service failing leaves the other alone.

It is fetched only while wanted, on its interval (and, for the forecast, just after local midnight). A failure retries
after a minute, doubling up to the interval. The last good report is served for three hours, as one object until a new
one arrives. Nothing here logs a URL.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta, tzinfo

from director.activities.model import WEATHER_AIR, WEATHER_FORECAST
from director.clock import Clock
from director.ha import EntityData
from director.location import LocationSource
from director.sun import Sun
from director.weather.fetch import OpenMeteoFetch, WeatherFetchFailed
from director.weather.forecast import air_data, forecast_data, parse_air, parse_forecast
from director.weather.parse import WeatherParseError

_LOGGER = logging.getLogger(__name__)

FORECAST_POLL_S = 900.0
AIR_POLL_S = 3600.0
STALE_S = 3 * 3600.0
RETRY_S = 60.0
MIDNIGHT_DELAY_S = 5.0

Listener = Callable[[], None]
Build = Callable[[bytes, tzinfo], EntityData]


class PolledReport:
    def __init__(self, entity_id: str, fetch: OpenMeteoFetch, build: Build, clock: Clock, location: LocationSource,
                 wanted: Callable[[], bool], poll_s: float, stale_s: float, at_midnight: bool) -> None:
        self._entity_id = entity_id
        self._fetch = fetch
        self._build = build
        self._clock = clock
        self._location = location
        self._wanted = wanted
        self._poll_s = poll_s
        self._stale_s = stale_s
        self._at_midnight = at_midnight
        self._generation = 0  # bumped on a location change, so a reply in flight across it is discarded
        self._announced: EntityData | None = None
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._wake = asyncio.Event()
        self._forget()

    def _forget(self) -> None:
        """No data, and nothing tried: due at once."""
        self._data: EntityData | None = None
        self._fetched_at = 0.0  # epoch seconds of the last success
        self._tried_at: float | None = None  # epoch seconds of the last attempt
        self._retry_at = 0.0  # epoch seconds of the next attempt
        self._failures = 0

    # ---- the entity -------------------------------------------------------------------------------

    def entity(self, entity_id: str) -> EntityData | None:
        """The last report, or None before the first and once it is too old."""
        if entity_id != self._entity_id or self._data is None:
            return None
        return self._data if self._now() - self._fetched_at < self._stale_s else None

    # ---- listeners and wake-ups -------------------------------------------------------------------

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when the report changes or goes stale. Returns a function that removes it."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Look again: it may be wanted now. It is fetched only if due."""
        self._wake.set()

    def location_changed(self) -> None:
        """The home moved: forget the old place's report now, and fetch the new point."""
        self._generation += 1
        self._forget()
        self._announce()
        self.wake()

    # ---- polling ----------------------------------------------------------------------------------

    async def run(self) -> None:
        while True:
            if self._wanted() and self._is_due():
                await self._poll()
            self._announce()
            await self._pause()

    def _now(self) -> float:
        return self._clock.now().timestamp()

    def _midnight_after_delay(self, days_ahead: int) -> float:
        """When the midnight refresh is due, `days_ahead` local days from today's."""
        zone = self._location().zone
        day = self._clock.now().astimezone(zone).date() + timedelta(days=days_ahead)
        return datetime.combine(day, time(), zone).timestamp() + MIDNIGHT_DELAY_S

    def _is_due(self) -> bool:
        now, tried = self._now(), self._tried_at
        if tried is None or now >= self._retry_at or now < tried:  # the last: the wall clock was set back
            return True
        return self._at_midnight and tried < self._midnight_after_delay(0) <= now

    def _sleep_s(self) -> float:
        """Until the next fetch or the report going stale, whichever is first; never longer than one interval."""
        now = self._now()
        edges = [self._fetched_at + self._stale_s] if self._data is not None else []
        if self._wanted():
            edges.append(self._retry_at)
            if self._at_midnight:
                edges += [self._midnight_after_delay(0), self._midnight_after_delay(1)]
        return min([edge - now for edge in edges if edge > now] + [self._poll_s])

    async def _pause(self) -> None:
        woken = asyncio.create_task(self._wake.wait())
        timer = asyncio.create_task(self._clock.sleep(self._sleep_s()))
        try:
            await asyncio.wait({woken, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (woken, timer):
                task.cancel()
            await asyncio.gather(woken, timer, return_exceptions=True)
        self._wake.clear()

    async def _poll(self) -> None:
        generation, where, started = self._generation, self._location(), self._now()
        data, error = None, None
        try:
            reply = await self._fetch(where.lat, where.lon)
            if generation != self._generation:
                return  # the old place's reply: the new one is still due
            if reply.status != 200:
                raise WeatherFetchFailed(f"HTTP {reply.status}")
            data = self._build(reply.body, where.zone)
        except (WeatherFetchFailed, WeatherParseError) as exc:
            if generation != self._generation:
                return
            error = exc
        self._tried_at = started
        if data is None:
            if not self._failures:
                _LOGGER.warning("%s fetch failed: %s", self._entity_id, error)
            self._retry_at = self._now() + min(RETRY_S * 2 ** self._failures, self._poll_s)
            self._failures = min(self._failures + 1, 16)  # past any interval, and no runaway power
            return
        if self._failures:
            _LOGGER.info("%s fetch recovered", self._entity_id)
        self._failures = 0
        self._data, self._fetched_at = data, self._now()
        self._retry_at = self._fetched_at + self._poll_s

    def _announce(self) -> None:
        """Tell the listeners when what `entity()` would answer has changed since they last heard."""
        current = self.entity(self._entity_id)
        if current is self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("%s listener failed", self._entity_id)


def forecast_report(fetch: OpenMeteoFetch, clock: Clock, location: LocationSource, wanted: Callable[[], bool],
                    sun: Sun) -> PolledReport:
    def build(body: bytes, tz: tzinfo) -> EntityData:
        return forecast_data(parse_forecast(body, tz, lambda day: (sun.sunrise(day), sun.sunset(day))))

    return PolledReport(WEATHER_FORECAST, fetch, build, clock, location, wanted, FORECAST_POLL_S, STALE_S,
                        at_midnight=True)


def air_report(fetch: OpenMeteoFetch, clock: Clock, location: LocationSource,
               wanted: Callable[[], bool]) -> PolledReport:
    return PolledReport(WEATHER_AIR, fetch, lambda body, tz: air_data(parse_air(body)), clock, location, wanted,
                        AIR_POLL_S, STALE_S, at_midnight=False)
