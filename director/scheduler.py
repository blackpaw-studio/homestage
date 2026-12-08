"""Daily golden-hour windows around local sunset. Pure: the time is passed in."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from astral import Observer
from astral.sun import sunset

from director.config import LocationConfig


class WindowOffsets(Protocol):
    """Minutes around sunset; may be negative (WindowConfig, or the UI's WindowSettings)."""

    before_min: int
    after_min: int


@dataclass(frozen=True)
class Window:
    """A tz-aware [start, end) interval."""

    start: datetime
    end: datetime

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


class Scheduler:
    """Computes the window for a local date: sunset - before_min .. sunset + after_min."""

    def __init__(self, location: LocationConfig, window: WindowOffsets) -> None:
        self._observer = Observer(latitude=location.lat, longitude=location.lon)
        self._zone = location.zone
        self._before = timedelta(minutes=window.before_min)
        self._after = timedelta(minutes=window.after_min)

    def local_date(self, moment: datetime) -> date:
        return moment.astimezone(self._zone).date()

    def sunset_for(self, day: date) -> datetime:
        return sunset(self._observer, date=day, tzinfo=self._zone)

    def window_for(self, day: date) -> Window:
        sun_down = self.sunset_for(day)
        return Window(start=sun_down - self._before, end=sun_down + self._after)

    def active_or_next(self, now: datetime) -> Window:
        """Today's window until it ends; from its end onwards, tomorrow's."""
        today = self.local_date(now)
        window = self.window_for(today)
        if now < window.end:
            return window
        return self.window_for(today + timedelta(days=1))

    def next_start_after(self, now: datetime) -> datetime:
        """Start of the first window that begins strictly after now."""
        today = self.local_date(now)
        for offset in range(3):
            start = self.window_for(today + timedelta(days=offset)).start
            if start > now:
                return start
        raise RuntimeError("no window start within 3 days")  # pragma: no cover
