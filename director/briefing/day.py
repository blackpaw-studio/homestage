"""The `briefing.day` virtual entity: today's events, tomorrow's first and tonight's games, joined from the two
agenda pollers and the sports scores. It holds nothing: everything is read when asked."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta, tzinfo
from types import MappingProxyType
from typing import Protocol

from director.activities.model import BRIEFING_DAY
from director.agenda.events import Event, unended
from director.agenda.poller import DayEvents
from director.briefing.games import games_today
from director.briefing.model import DayBriefing
from director.clock import Clock
from director.ha import EntityData
from director.settings import EffectiveSettings

Listener = Callable[[], None]


class _Listened(Protocol):
    def add_listener(self, listener: Listener) -> Callable[[], None]: ...


class Agenda(_Listened, Protocol):
    def day_events(self) -> DayEvents: ...


class Sports(_Listened, Protocol):
    def entity(self, entity_id: str) -> EntityData | None: ...


class BriefingDay:
    def __init__(self, today: Agenda, tomorrow: Agenda, sports: Sports, settings: Callable[[], EffectiveSettings],
                 clock: Clock, zone: Callable[[], tzinfo]) -> None:
        self._today = today
        self._tomorrow = tomorrow
        self._sports = sports
        self._settings = settings
        self._clock = clock
        self._zone = zone

    def entity(self, entity_id: str) -> EntityData | None:
        """The state is how many of today's events are left."""
        if entity_id != BRIEFING_DAY:
            return None
        now, zone = self._clock.now(), self._zone()
        found = self._today.day_events()
        today = found.events if found.loaded else None
        day = DayBriefing(today, today is not None and found.loaded == found.listed, self._first_tomorrow(),
                          games_today(self._settings(), self._sports.entity, now, zone))
        return EntityData(str(len(unended(today or (), now))), MappingProxyType({"day": day}))

    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` when either day's events or a followed team's game changes. Returns a remover."""
        removers = tuple(part.add_listener(listener) for part in (self._today, self._tomorrow, self._sports))

        def remove() -> None:
            for remover in removers:
                remover()

        return remove

    def _first_tomorrow(self) -> Event | None:
        """The first timed event that starts tomorrow, else the first all-day one."""
        zone = self._zone()
        tomorrow = self._clock.now().astimezone(zone).date() + timedelta(days=1)
        events = self._tomorrow.day_events().events
        timed = (e for e in events if not e.all_day and e.start.astimezone(zone).date() == tomorrow)
        return next(timed, next((e for e in events if e.all_day), None))
