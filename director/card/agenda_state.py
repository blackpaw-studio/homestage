"""What an agenda card says: the day's date, the hero event, an all-day line and the timed events after it.

Pure: the `agenda.today` entity and "now" in; `AgendaContent` (already formatted strings) out. Past events are never
listed. An event in progress is the hero ("Now"), else the next timed one ("Next"), else the all-day events
("Today"). The layout decides how many rows fit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, tzinfo

from director.agenda.events import Event, from_attr, in_progress, unended, upcoming_timed
from director.card.format import clock_time, span
from director.ha import EntityData

SECONDS_PER_MIN = 60
ALL_DAY_JOIN = ", "


@dataclass(frozen=True)
class AgendaHero:
    status: str  # "Now", "Next" or "Today": gold
    detail: str  # " · 18 min left", " · 3:15 PM" or "": grey, on the status line
    title: str


@dataclass(frozen=True)
class AgendaRow:
    title: str
    when: str  # the start, "12:00 PM"


@dataclass(frozen=True)
class AgendaContent:
    date: str  # "Monday, December 21"
    hero: AgendaHero | None
    all_day: tuple[str, ...]  # the all-day row's titles; empty when there are none or the hero already shows them
    rows: tuple[AgendaRow, ...]  # every other timed event still to come, soonest first


def agenda_content(entity: EntityData | None, now: datetime, tz: tzinfo) -> AgendaContent:
    local = now.astimezone(tz)
    date = f"{local:%A, %B} {local.day}"
    live = unended(_events(entity, tz), now)
    all_day = tuple(e.summary for e in live if e.all_day)
    running, ahead = in_progress(live, now), upcoming_timed(live, now)
    focus = (running or ahead or (None,))[0]
    others = tuple(e for e in ahead if e is not focus)  # only what is still ahead: a second running event is not listed
    rows = tuple(AgendaRow(e.summary, clock_time(e.start, tz)) for e in others)
    if focus is not None:
        return AgendaContent(date, _hero(focus, now, tz), all_day, rows)
    if all_day:
        return AgendaContent(date, AgendaHero("Today", "", ALL_DAY_JOIN.join(all_day)), (), ())
    return AgendaContent(date, None, (), ())


def _events(entity: EntityData | None, tz: tzinfo) -> tuple[Event, ...]:
    raw = None if entity is None else entity.attributes.get("events")
    if not isinstance(raw, (list, tuple)):
        return ()
    found = []
    for row in raw:
        try:
            found.append(from_attr(row, tz))
        except (KeyError, TypeError, ValueError):
            continue  # an unreadable event is skipped, never an error card
    return tuple(found)


def _hero(event: Event, now: datetime, tz: tzinfo) -> AgendaHero:
    if event.start <= now:
        left = max(1, math.ceil((event.end - now).total_seconds() / SECONDS_PER_MIN))
        return AgendaHero("Now", f" · {span(left * SECONDS_PER_MIN)} left", event.summary)
    return AgendaHero("Next", f" · {clock_time(event.start, tz)}", event.summary)
