"""Which calendar event the "next up" chip shows, and when it next looks different. Pure: the `agenda.today`
attributes, "now" and the lead in; no clock, no drawing.

An event shows from `lead_min` minutes before its start until five minutes after it (or its end, if that is sooner):
the countdown, then "Now". Of several in that span the one starting soonest wins, so an event in its "Now" tail
holds the chip until the tail expires and the next event takes over. All-day events never show.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from director.agenda.events import Event, from_attr

NOW_TAIL = timedelta(minutes=5)  # how long after the start the chip reads "Now"
SOON_MIN = 5  # at or under this many minutes the countdown is gold
SECONDS_PER_MIN = 60


@dataclass(frozen=True)
class NextUp:
    summary: str
    start: datetime
    end: datetime
    minutes: int  # whole minutes to the start, rounded up; 0 once it has started ("Now")


def _timed(attributes: Mapping[str, Any]) -> tuple[Event, ...]:
    raw = attributes.get("events")
    if not isinstance(raw, (list, tuple)):
        return ()
    found = []
    for row in raw:
        try:
            event = from_attr(row, timezone.utc)  # timed events carry their offset; the zone is only for dates
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not event.all_day:
            found.append(event)
    return tuple(found)


def _shown_until(event: Event) -> datetime:
    return min(event.end, event.start + NOW_TAIL)


def next_up(attributes: Mapping[str, Any], now: datetime, lead_min: int) -> NextUp | None:
    lead = timedelta(minutes=lead_min)
    inside = [e for e in _timed(attributes) if e.start - lead <= now < _shown_until(e)]
    if not inside:
        return None
    event = min(inside, key=lambda e: (e.start, e.end, e.summary))
    minutes = 0 if now >= event.start else math.ceil((event.start - now).total_seconds() / SECONDS_PER_MIN)
    return NextUp(event.summary, event.start, event.end, minutes)


def countdown_step(attributes: Mapping[str, Any], now: datetime, lead_min: int) -> int | None:
    """What the countdown reads (minutes, 0 for "Now"), or None when nothing shows: it changes when the chip does."""
    shown = next_up(attributes, now, lead_min)
    return None if shown is None else shown.minutes


def next_change_in(attributes: Mapping[str, Any], now: datetime, lead_min: int) -> float | None:
    """Seconds until the chip appears, its countdown turns over, or it hides; None when nothing is left to happen."""
    lead = timedelta(minutes=lead_min)
    instants = [t for e in _timed(attributes) for t in (e.start - lead, _shown_until(e))]
    shown = next_up(attributes, now, lead_min)
    if shown is not None and shown.minutes > 0:
        instants.append(shown.start - timedelta(minutes=shown.minutes - 1))  # the label turns over here
    ahead = [t for t in instants if t > now]
    return min((t - now).total_seconds() for t in ahead) if ahead else None
