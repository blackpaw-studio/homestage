"""Sun events for a location: a small protocol with an astral implementation.

Times are tz-aware in the location's zone. Where the sun doesn't cross the needed
elevation that day (polar latitudes), astral raises ValueError; that becomes None.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from astral import Observer
from astral.sun import SunDirection, golden_hour, sunrise, sunset

from director.config import LocationConfig
from director.location import LocationSource


class Sun(Protocol):
    def sunrise(self, day: date) -> datetime | None: ...

    def sunset(self, day: date) -> datetime | None: ...

    def golden_hour(self, day: date, rising: bool) -> tuple[datetime, datetime] | None: ...


class AstralSun:
    """Sun events for the location right now: read from the source on every call, so a move applies at once."""

    def __init__(self, location: LocationSource) -> None:
        self._location = location
        self._cached: tuple[LocationConfig, Observer, ZoneInfo] | None = None

    def _where(self) -> tuple[Observer, ZoneInfo]:
        location = self._location()
        if self._cached is None or self._cached[0] != location:
            self._cached = (location, Observer(latitude=location.lat, longitude=location.lon), location.zone)
        return self._cached[1], self._cached[2]

    def sunrise(self, day: date) -> datetime | None:
        observer, zone = self._where()
        try:
            return sunrise(observer, date=day, tzinfo=zone)
        except ValueError:
            return None

    def sunset(self, day: date) -> datetime | None:
        observer, zone = self._where()
        try:
            return sunset(observer, date=day, tzinfo=zone)
        except ValueError:
            return None

    def golden_hour(self, day: date, rising: bool) -> tuple[datetime, datetime] | None:
        direction = SunDirection.RISING if rising else SunDirection.SETTING
        observer, zone = self._where()
        try:
            start, end = golden_hour(observer, date=day, direction=direction, tzinfo=zone)
        except ValueError:
            return None
        return start, end
