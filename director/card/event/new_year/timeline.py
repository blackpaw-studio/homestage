"""Which moment of the show a frame is for. Pure: what it remembers is handed back and in again.

`t` is seconds from midnight (negative counts down), except in a preview, where it is seconds since the preview began.
No shell is fired after `until`. "Clock" everywhere is the time the frame will be seen: now plus the playback delay.

The entity has the say when it has one: `on` celebrates, `off` after `on` calms. Anything else, including a lost
connection, starts nothing and, for a while, stops nothing; otherwise the clock decides.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone, tzinfo

from director.card import ENCODE_FPS
from director.card.event.choreography import next_t

FIREWORKS_S = 60.0  # by clock alone, how long the celebration lasts
EARLY_S = 15.0  # an entity on this close before midnight is midnight's own (clocks differ), not a preview
LATE_S = 3600.0  # one first seen on this long after midnight is a preview
HOLD_S = 180.0  # a celebration the entity started outlasts this much of not hearing from it
JUMP_S = 1.0  # a change bigger than this is taken at once; smaller ones are eased in


@dataclass(frozen=True)
class Show:
    """A celebration the entity started."""

    began: datetime | None  # when a preview began, as seen; None for midnight's own
    heard: datetime  # the last look that found the entity on
    until: float = math.inf  # set once the entity turns off
    ends: datetime | None = None  # a preview stopped before midnight gives way to it


State = Show | None


def year_for(seen: datetime) -> int:
    """The year being greeted at the local time `seen`: in January the current one, otherwise the coming one."""
    return seen.year if seen.month == 1 else seen.year + 1


def _midnight(seen: datetime, tz: tzinfo) -> datetime:
    """The midnight the card is about, in UTC: in one zone, differences would ignore daylight saving."""
    return datetime(year_for(seen.astimezone(tz)), 1, 1, tzinfo=tz).astimezone(timezone.utc)


def _started(seen: datetime, since: float) -> Show:
    return Show(None if -EARLY_S <= since < LATE_S else seen, seen)


def _current(show: State, seen: datetime, since: float) -> State:
    """`show`, unless the clock has left it behind."""
    if show is None:
        return None
    if show.ends is not None and seen >= show.ends:
        return None
    if show.began is None:
        return None if since < -EARLY_S else show  # the clock went back before midnight
    return replace(show, began=seen) if seen < show.began else show


def _unheard(show: Show, seen: datetime, since: float) -> State:
    """A running show that has had no word for too long goes back to the clock. After midnight it stops firing
    rather than vanishing, so what is in the air burns out."""
    if (seen - show.heard).total_seconds() <= HOLD_S:
        return show
    if show.began is None and since >= 0:
        return replace(show, until=max(since, FIREWORKS_S))
    return None


def _follow(show: State, seen: datetime, midnight: datetime, entity: str | None) -> State:
    since = (seen - midnight).total_seconds()
    show = _current(show, seen, since)
    running = show is not None and show.until == math.inf
    if entity == "on":
        return replace(show, heard=seen) if running else _started(seen, since)
    if not running:
        return show
    if entity != "off":
        return _unheard(show, seen, since)
    if show.began is None:
        return None if since < 0 else replace(show, until=since)  # before midnight: the countdown goes on
    return replace(show, until=(seen - show.began).total_seconds(), ends=midnight if seen < midnight else None)


def _paced(target: float, prev: float | None) -> float:
    """Even steps in whole frames while close to `target`; a real change is taken at once."""
    t = target if prev is None or abs(target - prev) > JUMP_S else next_t(prev, target)
    return round(t * ENCODE_FPS) / ENCODE_FPS


def step(show: State, now: datetime, delay_s: float, tz: tzinfo, entity: str | None,
         prev_t: float | None) -> tuple[State, float, float]:
    """(what to remember, t, until) for the frame drawn at `now`. `entity` is its state, None when not known."""
    seen = now.astimezone(timezone.utc) + timedelta(seconds=delay_s)
    midnight = _midnight(seen, tz)
    show = _follow(show, seen, midnight, entity)
    since = (seen - midnight).total_seconds()
    if show is None:
        return None, _paced(since, prev_t), FIREWORKS_S
    t = since if show.began is None else (seen - show.began).total_seconds()
    return show, _paced(t, prev_t), show.until
