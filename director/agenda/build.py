"""The agenda poller and its sources, built from the settings: one ``CalendarSource`` per calendar.

A source is kept while the configuration it was built from is unchanged, so it (and the poller's last good events
for it) survives a settings save that touched something else. ICS links and CalDAV calendars are built by the
factories in ``NativeFactories``; a kind without one has no sources.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator, Mapping
from dataclasses import dataclass
from datetime import tzinfo
from functools import partial

from director.agenda.config import CalDavAccount, IcsLink, PickedCalendar
from director.agenda.ha_source import HaCalendar
from director.agenda.poller import AgendaPoller, CalendarState, Fetch
from director.agenda.source import CalendarSource
from director.agenda.wanted import wants_agenda
from director.clock import Clock
from director.settings import EffectiveSettings

Settings = Callable[[], EffectiveSettings]
IcsFactory = Callable[[IcsLink], CalendarSource]
# (source id, account, one of its ticked calendars)
CalDavFactory = Callable[[str, CalDavAccount, PickedCalendar], CalendarSource]


@dataclass(frozen=True)
class NativeFactories:
    ics: IcsFactory | None = None
    caldav: CalDavFactory | None = None


class CalendarSources:
    """The sources for the calendars listed now."""

    def __init__(self, settings: Settings, ha_fetch: Fetch, calendar_state: CalendarState,
                 native: NativeFactories) -> None:
        self._settings = settings
        self._ha_fetch = ha_fetch
        self._calendar_state = calendar_state
        self._native = native
        # Swapped, never mutated: a card render may ask from another thread.
        self._built: Mapping[Hashable, CalendarSource] = {}

    def __call__(self) -> tuple[CalendarSource, ...]:
        previous = self._built
        built = {key: previous[key] if key in previous else make() for key, make in self._configured()}
        self._built = built
        return tuple(built.values())

    def _configured(self) -> Iterator[tuple[Hashable, Callable[[], CalendarSource]]]:
        """(what the source depends on, how to build it) for every listed calendar. A rename is not in the key."""
        settings = self._settings()
        for entity_id in settings.calendars:
            yield entity_id, partial(HaCalendar, entity_id, self._ha_fetch, self._calendar_state,
                                     lambda: self._settings().calendars)
        for config in settings.calendar_sources:
            if isinstance(config, IcsLink) and self._native.ics is not None:
                yield (config.id, config.url), partial(self._native.ics, config)
            elif isinstance(config, CalDavAccount) and self._native.caldav is not None:
                for calendar in config.calendars:
                    source_id = f"{config.id}/{calendar.id}"
                    key = (source_id, config.server, config.username, config.password, calendar.url)
                    yield key, partial(self._native.caldav, source_id, config, calendar)


def build_agenda(settings: Settings, ha_fetch: Fetch, calendar_state: CalendarState, clock: Clock,
                 zone: Callable[[], tzinfo], native: NativeFactories = NativeFactories()) -> AgendaPoller:
    sources = CalendarSources(settings, ha_fetch, calendar_state, native)
    return AgendaPoller(sources, clock, zone, lambda: wants_agenda(settings()))
