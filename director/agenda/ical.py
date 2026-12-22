"""iCalendar bytes (an ICS feed or a CalDAV resource) to the events overlapping a window.

Pure: no clock or I/O. Each series (the components sharing a UID) is expanded on its own, so one that
can't be read is skipped without losing the others. Times come out in the home zone, which floating
times are taken to be in, unless the feed declares its own with X-WR-TIMEZONE.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, tzinfo

import x_wr_timezone
from icalendar import Calendar, Component
from recurring_ical_events import EventAdapter, Series

from director.agenda.events import BUSY, Event
from director.agenda.source import CalendarFailed

_LOGGER = logging.getLogger(__name__)

# Rules finer than this would make one event cost millions of steps to expand.
_TOO_FREQUENT = frozenset({"SECONDLY", "MINUTELY"})
_MAX_TIMES_PER_HOUR = 60  # the same limit for rules that list their minutes and seconds


def expand(body: bytes, start: datetime, end: datetime, tz: tzinfo) -> tuple[Event, ...]:
    """The events overlapping [start, end) in `tz`, all-day first and then by start.

    Raises ``CalendarFailed("not a calendar")`` when the body as a whole isn't iCalendar.
    """
    found: list[Event] = []
    for calendar in _calendars(body):
        for components in _series(calendar):
            try:
                found.extend(_occurrences(calendar, components, start, end, tz))
            except Exception as error:  # a feed can break the parser libraries in arbitrary ways
                _LOGGER.debug("Skipping an unreadable calendar event (%s)", type(error).__name__)
    return tuple(sorted(found, key=lambda e: (not e.all_day, e.start, e.end, e.summary)))


def _calendars(body: bytes) -> list[Component]:
    try:
        calendars = Calendar.from_ical(body, multiple=True)
    except Exception:
        raise CalendarFailed("not a calendar") from None
    if not calendars or any(c.name != "VCALENDAR" for c in calendars):
        raise CalendarFailed("not a calendar") from None
    return calendars


def _series(calendar: Component) -> Iterable[list[Component]]:
    by_uid: dict[object, list[Component]] = {}
    for event in calendar.walk("VEVENT"):
        uid = event.get("UID")
        by_uid.setdefault(id(event) if uid is None else str(uid), []).append(event)
    return by_uid.values()


def _occurrences(calendar: Component, components: list[Component], start: datetime, end: datetime,
                 tz: tzinfo) -> list[Event]:
    if any(_is_runaway(c) for c in components):
        return []
    adapters = [a for c in _in_declared_zone(calendar, components) if (a := _readable(c)) is not None]
    if not adapters:
        return []
    found = (_event(o.as_component(False), tz) for o in Series(adapters).between(start, end))
    return [e for e in found if e is not None and e.start < end and e.end > start]


def _is_runaway(event: Component) -> bool:
    rules = event.get("RRULE", [])
    return any(
        any(str(f).upper() in _TOO_FREQUENT for f in rule.get("FREQ", []))
        or any(interval < 1 for interval in rule.get("INTERVAL", []))
        or len(rule.get("BYMINUTE", [0])) * len(rule.get("BYSECOND", [0])) > _MAX_TIMES_PER_HOUR
        for rule in (rules if isinstance(rules, list) else [rules]))


def _in_declared_zone(calendar: Component, components: list[Component]) -> list[Component]:
    """Apply Google's X-WR-TIMEZONE, which moves UTC and floating times into the named zone."""
    declared = calendar.get("X-WR-TIMEZONE")
    if declared is None:
        return components
    wrapper = Calendar()
    wrapper["X-WR-TIMEZONE"] = declared
    wrapper.subcomponents = list(components)
    return x_wr_timezone.to_standard(wrapper).subcomponents


def _readable(event: Component) -> EventAdapter | None:
    """The library's view of one component, or None if its times can't be read."""
    try:
        adapter = EventAdapter(event)
        adapter.span, adapter.recurrence_ids  # noqa: B018 - both parse lazily and raise on bad values
    except Exception as error:
        _LOGGER.debug("Skipping a calendar event with unreadable times (%s)", type(error).__name__)
        return None
    return adapter


def _event(component: Component, tz: tzinfo) -> Event | None:
    if _text(component, "STATUS").upper() == "CANCELLED":
        return None
    first, last = component["DTSTART"].dt, component["DTEND"].dt
    all_day = not isinstance(first, datetime)
    if all_day and last <= first:
        last = first + timedelta(days=1)
    begins, ends = _local(first, tz), _local(last, tz)
    if ends <= begins:  # lasts no time: Home Assistant's events drop these too (events.py)
        return None
    return Event(_text(component, "SUMMARY") or BUSY, begins, ends, all_day, _text(component, "LOCATION") or None)


def _text(component: Component, name: str) -> str:
    value = component.get(name, "")
    return str(value[0] if isinstance(value, list) else value).strip()


def _local(moment: date, tz: tzinfo) -> datetime:
    if not isinstance(moment, datetime):
        return datetime.combine(moment, time.min, tzinfo=tz)
    return moment.replace(tzinfo=tz) if moment.tzinfo is None else moment.astimezone(tz)
