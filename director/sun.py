"""Sun events for a location: a small protocol with an astral implementation.

Times are tz-aware in the location's zone. Where the sun doesn't cross the needed
elevation that day (polar latitudes), astral raises ValueError; that becomes None.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol

from astral import Observer
from astral.sun import SunDirection, golden_hour, sunrise, sunset

from director.config import LocationConfig


class Sun(Protocol):
    def sunrise(self, day: date) -> datetime | None: ...

    def sunset(self, day: date) -> datetime | None: ...

    def golden_hour(self, day: date, rising: bool) -> tuple[datetime, datetime] | None: ...


class AstralSun:
    def __init__(self, location: LocationConfig) -> None:
        self._observer = Observer(latitude=location.lat, longitude=location.lon)
        self._zone = location.zone

    def sunrise(self, day: date) -> datetime | None:
        try:
            return sunrise(self._observer, date=day, tzinfo=self._zone)
        except ValueError:
            return None

    def sunset(self, day: date) -> datetime | None:
        try:
            return sunset(self._observer, date=day, tzinfo=self._zone)
        except ValueError:
            return None

    def golden_hour(self, day: date, rising: bool) -> tuple[datetime, datetime] | None:
        direction = SunDirection.RISING if rising else SunDirection.SETTING
        try:
            start, end = golden_hour(self._observer, date=day, direction=direction, tzinfo=self._zone)
        except ValueError:
            return None
        return start, end
