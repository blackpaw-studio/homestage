"""The agenda's pure model: HA's `calendar.get_events` response as one sorted, deduped local day.

Everything is normalized to one zone (the home location's), so a timed event in any offset and an all-day event
(date-only strings, exclusive end) are comparable. No clock or I/O: callers pass `now`.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

_LOGGER = logging.getLogger(__name__)

BUSY = "Busy"


@dataclass(frozen=True)
class Event:
    """One calendar event. An all-day event runs local midnight to local midnight with an exclusive end."""

    summary: str
    start: datetime
    end: datetime
    all_day: bool
    location: str | None = None


def day_bounds(day: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """Local midnight to the next local midnight (23 or 25 hours across a DST change)."""
    return (datetime.combine(day, time.min, tzinfo=tz), datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz))


def parse(response: object, tz: tzinfo, day: date) -> tuple[Event, ...]:
    """The events of `day` across every calendar in `response`, merged. Rows that don't parse and calendars that
    didn't answer are skipped."""
    return merge(read(response, tz), tz, day)


def merge(events: Iterable[Event], tz: tzinfo, day: date) -> tuple[Event, ...]:
    """The events of `day` from any number of calendars: all-day first, then timed by start. The same summary
    and start on two calendars is one event."""
    start, end = day_bounds(day, tz)
    found = (e for e in events if e.start < end and e.end > start)
    unique = {(e.summary, e.start): e for e in reversed(sorted(found, key=_order))}
    return tuple(sorted(unique.values(), key=_order))


def _order(event: Event) -> tuple:
    return (not event.all_day, event.start, event.end, event.summary)


def read(response: object, tz: tzinfo) -> Iterable[Event]:
    """Every readable event in a `calendar.get_events` response, in `tz`."""
    if not isinstance(response, Mapping):
        return
    for calendar in response.values():
        rows = calendar.get("events") if isinstance(calendar, Mapping) else None
        if not isinstance(rows, list):
            continue
        for row in rows:
            event = _event(row, tz)
            if event is not None:
                yield event


def _event(row: object, tz: tzinfo) -> Event | None:
    if not isinstance(row, Mapping):
        return None
    try:
        start, all_day = _moment(row.get("start"), tz)
        end, _ = _moment(row.get("end"), tz)
    except (TypeError, ValueError):
        _LOGGER.debug("Skipping a calendar event with unreadable times")
        return None
    if end <= start:
        return None
    summary = row.get("summary")
    location = row.get("location")
    return Event(summary.strip() if isinstance(summary, str) and summary.strip() else BUSY, start, end, all_day,
                 location.strip() if isinstance(location, str) and location.strip() else None)


def _moment(raw: object, tz: tzinfo) -> tuple[datetime, bool]:
    """(local instant, is it a date-only value). Raises ValueError/TypeError on anything else."""
    if not isinstance(raw, str):
        raise TypeError("not a string")
    if len(raw) == 10:  # YYYY-MM-DD: an all-day boundary
        return datetime.combine(date.fromisoformat(raw), time.min, tzinfo=tz), True
    moment = datetime.fromisoformat(raw)
    return (moment.replace(tzinfo=tz) if moment.tzinfo is None else moment.astimezone(tz)), False


def unended(events: Iterable[Event], now: datetime) -> tuple[Event, ...]:
    """Events whose end is still ahead (an event ending exactly now has ended)."""
    return tuple(e for e in events if e.end > now)


def in_progress(events: Iterable[Event], now: datetime) -> tuple[Event, ...]:
    """Timed events that have started and not ended: all-day events are never "now"."""
    return tuple(e for e in events if not e.all_day and e.start <= now < e.end)


def upcoming_timed(events: Iterable[Event], now: datetime) -> tuple[Event, ...]:
    """Timed events yet to start, soonest first."""
    return tuple(sorted((e for e in events if not e.all_day and e.start > now), key=_order))


def next_end(events: Iterable[Event], now: datetime) -> datetime | None:
    """The earliest end after `now`: when the count of unended events next drops."""
    return min((e.end for e in events if e.end > now), default=None)


def to_attr(event: Event) -> dict[str, Any]:
    """The wire shape of the entity's `events` attribute: ISO strings, date-only for an all-day event."""
    fmt = (lambda d: d.date().isoformat()) if event.all_day else (lambda d: d.isoformat())
    return {"summary": event.summary, "start": fmt(event.start), "end": fmt(event.end), "all_day": event.all_day,
            "location": event.location}


def from_attr(raw: Mapping[str, Any], tz: tzinfo) -> Event:
    """The inverse of `to_attr`."""
    start, _ = _moment(raw["start"], tz)
    end, _ = _moment(raw["end"], tz)
    return Event(raw["summary"], start, end, bool(raw["all_day"]), raw.get("location"))
