"""The `weather.rain` virtual entity: the next hour of rain at the home point, polled while an activity wants it.

Pirate Weather (per-minute, every 5 minutes) when the settings say `auto` and hold a key, otherwise Open-Meteo
(15-minute buckets, every 10). A failed Pirate Weather call logs once per streak and falls back to Open-Meteo for
that poll. The entity is built at read time from one immutable snapshot swapped by reference: Open-Meteo buckets that
have ended are dropped, and once too little of the hour is left for the rain contract (`rain_usable`) the entity is
unavailable (None). Nothing here logs a URL, and the Pirate Weather key only ever travels as a fetch argument.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType

from director.activities.model import WEATHER_RAIN
from director.activities.probe import COARSE_STEP_MIN, RAIN_MINUTES, rain_usable
from director.clock import Clock
from director.config import LocationConfig
from director.ha import EntityData
from director.location import LocationSource
from director.weather.config import WeatherSettings
from director.weather.fetch import OpenMeteoFetch, PirateFetch, WeatherFetchFailed, WeatherReply
from director.weather.parse import Point, WeatherParseError, parse_open_meteo, parse_pirate

_LOGGER = logging.getLogger(__name__)

OM_POLL_S = 600.0  # the model updates hourly, so this is well inside the free limits
PW_POLL_S = 300.0  # about 8.6k calls a month, inside the free 10k
OPEN_METEO, PIRATE = "open-meteo", "pirate-weather"
OM_STEP = timedelta(minutes=COARSE_STEP_MIN)
HOUR = timedelta(minutes=RAIN_MINUTES)

Listener = Callable[[], None]


@dataclass(frozen=True)
class _Snapshot:
    points: tuple[Point, ...]
    source: str


class RainNowcast:
    def __init__(self, om_fetch: OpenMeteoFetch, pw_fetch: PirateFetch, clock: Clock, location: LocationSource,
                 weather: Callable[[], WeatherSettings], wanted: Callable[[], bool]) -> None:
        self._om_fetch = om_fetch
        self._pw_fetch = pw_fetch
        self._clock = clock
        self._location = location
        self._weather = weather
        self._wanted = wanted
        self._generation = 0  # bumped on a location change, so a poll in flight across it is discarded
        self._snapshot: _Snapshot | None = None
        self._announced: _Snapshot | None = None  # what listeners last heard; None for unavailable
        self._failing = {OPEN_METEO: False, PIRATE: False}
        self._listeners: dict[int, Listener] = {}
        self._listener_ids = 0
        self._wake = asyncio.Event()

    # ---- the entity -------------------------------------------------------------------------------

    def entity(self, entity_id: str) -> EntityData | None:
        """The next hour of rain, or None before the first poll and once the data is too old to use."""
        snapshot = self._snapshot
        if entity_id != WEATHER_RAIN or snapshot is None:
            return None
        now = self._clock.now()
        attributes = self._attributes(snapshot, now)
        if not rain_usable(attributes, now):
            return None
        return EntityData(_peak(attributes["forecast"], now), MappingProxyType(attributes))

    def _attributes(self, snapshot: _Snapshot, now: datetime) -> dict:
        coarse = snapshot.source == OPEN_METEO
        points = tuple((at, mm) for at, mm in snapshot.points if not coarse or at + OM_STEP > now)
        zone = self._location().zone
        forecast = [{"datetime": at.astimezone(zone).isoformat(), "precipitation": mm} for at, mm in points]
        return {"forecast": forecast, "resolution_min": COARSE_STEP_MIN if coarse else 1, "source": snapshot.source}

    # ---- listeners and wake-ups -------------------------------------------------------------------

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when the rain changes or goes stale. Returns a function that removes it."""
        self._listener_ids += 1
        key = self._listener_ids
        self._listeners[key] = listener
        return lambda: self._listeners.pop(key, None) and None

    def wake(self) -> None:
        """Look again now: the set of activities wanting the rain may have changed."""
        self._wake.set()

    def settings_changed(self) -> None:
        """The provider or key may have changed: poll again now."""
        self.wake()

    def location_changed(self) -> None:
        """The home moved: forget the old place's rain now, and poll the new point."""
        self._generation += 1
        self._snapshot = None
        self._failing = {OPEN_METEO: False, PIRATE: False}
        self._announce()
        self.wake()

    # ---- polling ----------------------------------------------------------------------------------

    async def run(self) -> None:
        while True:
            if self._wanted():
                await self._poll()
            self._announce()
            await self._pause()

    async def _pause(self) -> None:
        """Wait one poll interval, or less when woken."""
        interval = PW_POLL_S if self._weather().uses_pirate else OM_POLL_S
        woken = asyncio.create_task(self._wake.wait())
        timer = asyncio.create_task(self._clock.sleep(interval))
        try:
            await asyncio.wait({woken, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (woken, timer):
                task.cancel()
            await asyncio.gather(woken, timer, return_exceptions=True)
        self._wake.clear()

    async def _poll(self) -> None:
        generation = self._generation
        where, settings = self._location(), self._weather()
        snapshot = None
        if settings.uses_pirate:
            snapshot = await self._try(PIRATE, self._pirate(settings, where))
        if snapshot is None and generation == self._generation:
            snapshot = await self._try(OPEN_METEO, self._open_meteo(where))
        if snapshot is not None and generation == self._generation:
            self._snapshot = snapshot  # else the location changed in flight: these are the old place's numbers

    async def _pirate(self, settings: WeatherSettings, where: LocationConfig) -> _Snapshot:
        reply = await self._pw_fetch(settings.pirate_weather_key or "", where.lat, where.lon)
        snapshot = _Snapshot(_points(reply, parse_pirate, where), PIRATE)
        now = self._clock.now()
        if not rain_usable(self._attributes(snapshot, now), now):  # else it would shadow the fallback, serving nothing
            raise WeatherParseError("the reply does not cover the next hour")
        return snapshot

    async def _open_meteo(self, where: LocationConfig) -> _Snapshot:
        reply = await self._om_fetch(where.lat, where.lon)
        return _Snapshot(_points(reply, parse_open_meteo, where), OPEN_METEO)

    async def _try(self, provider: str, attempt) -> _Snapshot | None:
        """One provider's poll: its snapshot, or None after logging a failure once per streak. The messages are a
        status, an exception type or a fixed phrase, never a URL."""
        try:
            snapshot = await attempt
        except (WeatherFetchFailed, WeatherParseError) as exc:
            if not self._failing[provider]:
                _LOGGER.warning("%s rain poll failed: %s", provider, exc)
            self._failing[provider] = True
            return None
        if self._failing[provider]:
            _LOGGER.info("%s rain poll recovered", provider)
        self._failing[provider] = False
        return snapshot

    def _announce(self) -> None:
        """Tell the listeners when what `entity()` would answer has changed since they last heard."""
        snapshot = self._snapshot
        current = snapshot if snapshot is not None and self.entity(WEATHER_RAIN) is not None else None
        if current is self._announced:
            return
        self._announced = current
        for listener in tuple(self._listeners.values()):
            try:
                listener()
            except Exception:  # one broken listener must not stop the poller
                _LOGGER.exception("rain listener failed")


def _points(reply: WeatherReply, parse: Callable[[bytes, object], tuple[Point, ...]],
            where: LocationConfig) -> tuple[Point, ...]:
    if reply.status != 200:
        raise WeatherFetchFailed(f"HTTP {reply.status}")
    points = parse(reply.body, where.zone)
    if not points:
        raise WeatherParseError("the reply holds no precipitation data")
    return points


def _peak(forecast: list[dict], now: datetime) -> str:
    """The heaviest rate (mm/h) in the next hour, as the entity's state."""
    ahead = [f["precipitation"] for f in forecast if datetime.fromisoformat(f["datetime"]) < now + HOUR]
    return str(round(max(ahead, default=0.0), 2))
