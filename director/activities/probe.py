"""What each template needs from its entity, and when it is active unless `active_when` says otherwise.

A probe never draws: it reads the entity and answers "is this data usable" and "is the default condition met". It
runs for every enabled activity on every selection, so it stays cheap and pure.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from director.activities.alerts import has_qualifying, instant
from director.activities.calendar import next_up
from director.activities.model import (
    DEFAULT_RAIN_ATTRIBUTE, Activity, AlertTemplate, CalendarTemplate, NowPlayingTemplate, RainTemplate,
    ScoreTemplate, TextTemplate,
)
from director.ha import EntityData

RAIN_THRESHOLD_MM = 0.1  # a minute above this counts as rain
RAIN_MAX_HOLD_MIN = 10  # a value holds across a gap this long (a 5-minute provider step, with slack), no longer
RAIN_MINUTES = 60  # the forecast must hold this many minutes, and the header shows this many
RAIN_MAX_AGE = timedelta(minutes=15)  # the first forecast minute may be this far behind now
RAIN_WET_COARSE = 0.4  # a 15-minute bucket is wet from here, mm/h: 0.1 mm a bucket, so drizzle noise stays dry
COARSE_STEP_MIN = 15  # the step of a feed that says `resolution_min: 15`
MINUTE = timedelta(minutes=1)
NOW_PLAYING_STATES = frozenset({"playing", "paused"})  # a stopped, idle or disconnected player has nothing to show
SCORE_REQUIRED = ("team_abbr", "opponent_abbr", "team_score", "opponent_score")
SCORE_LIVE_STATE = "IN"
SCORE_FINAL_STATE = "POST"
SCORE_NO_GAME_STATE = "NOT_FOUND"  # the built-in source's answer for a team with no game on the board


@dataclass(frozen=True)
class Valid:
    """The data is usable; `active` is the template's default condition. `drawable` is false when there is nothing
    to draw at all, whatever `active_when` says (an alert activity with no alert at its floor)."""

    active: bool
    drawable: bool = True


@dataclass(frozen=True)
class Invalid:
    reason: str


Verdict = Valid | Invalid


def _number(raw: object) -> float | None:
    return float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None


def resolution(attributes: Mapping[str, Any]) -> int:
    """The feed's step in minutes: 15 only when the entity says `resolution_min: 15` (a strict integer), else 1.
    Only the built-in rain source sets it, so a Home Assistant feed is always minutely."""
    marker = attributes.get("resolution_min")
    return COARSE_STEP_MIN if type(marker) is int and marker == COARSE_STEP_MIN else 1


def rain_series(attributes: Mapping[str, Any], attribute: str) -> tuple[tuple[datetime, float], ...] | None:
    """The per-minute `(time, mm/h)` list in `attribute`, in time order; None when it is missing or malformed."""
    raw = attributes.get(attribute)
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or not raw:
        return None
    points = []
    for item in raw:
        at = instant(item.get("datetime")) if isinstance(item, Mapping) else None
        mm = _number(item.get("precipitation")) if isinstance(item, Mapping) else None
        if at is None or mm is None:
            return None
        points.append((at, mm))
    return tuple(sorted(points))


@dataclass(frozen=True)
class RainWindow:
    """The next RAIN_MINUTES minutes of rain, the first being the minute `now` is in. Only the first `known` hold
    data: a feed that is minutes old, or stops short, says nothing about the rest, which reads 0.0 here."""

    mm: tuple[float, ...]
    known: int


def rain_window(series: Sequence[tuple[datetime, float]], now: datetime, step: int = 1) -> RainWindow:
    """A point covers `step` minutes from its time (one for a minutely feed, 15 for a coarse one) and its value holds
    until the next point, across a gap of at most max(RAIN_MAX_HOLD_MIN, step) minutes (a provider reporting every
    5 minutes, or a feed that dropped an item, is not dry in between). A longer gap ends what is known where it
    starts, like the end of the feed: later points say nothing about the minutes before them. Several points in one
    minute keep the largest."""
    hold = max(RAIN_MAX_HOLD_MIN, step)
    first = now.replace(second=0, microsecond=0)
    by_slot: dict[int, float] = {}
    for at, mm in series:
        slot = (at - first) // MINUTE
        by_slot[slot] = max(by_slot.get(slot, 0.0), mm)
    if not by_slot:
        return RainWindow((0.0,) * RAIN_MINUTES, 0)
    slots = sorted(by_slot)
    cut = next((i for i, (a, b) in enumerate(zip(slots, slots[1:])) if b - a > hold and b > 0),
               len(slots) - 1)  # a gap that closed before this minute is history
    slots = slots[:cut + 1]
    last = slots[-1]
    # The latest point at or before each minute; a minute before the first point takes the first value.
    end = last + step  # the last point's own step is covered too
    mm = tuple(by_slot[slots[max(bisect_right(slots, i) - 1, 0)]] if i < end else 0.0 for i in range(RAIN_MINUTES))
    return RainWindow(mm, min(max(end, 0), RAIN_MINUTES))


def is_wet(mm: float, step: int) -> bool:
    """Whether a minute (or, for a coarse feed, a bucket) of `mm` mm/h counts as rain."""
    return mm >= RAIN_WET_COARSE if step > 1 else mm > RAIN_THRESHOLD_MM


def _rain(template: RainTemplate, entity: EntityData, now: datetime) -> Verdict:
    return _rain_verdict(entity.attributes, template.attribute, now)


def rain_usable(attributes: Mapping[str, Any], now: datetime, attribute: str = DEFAULT_RAIN_ATTRIBUTE) -> bool:
    """Whether a rain activity would accept these attributes at `now`: what a data source checks before it serves
    them, so it goes away exactly when the activity would stop drawing."""
    return not isinstance(_wet_minutes(attributes, attribute, now), Invalid)


def wet_flags(attributes: Mapping[str, Any], now: datetime,
              attribute: str = DEFAULT_RAIN_ATTRIBUTE) -> tuple[bool, ...] | None:
    """Whether each known minute from `now` is wet (index 0 is the minute `now` is in), by the threshold of the
    feed's resolution; None when the data is not usable. What a weather rule reads, so a rule and the rain
    activity never disagree."""
    flags = _wet_minutes(attributes, attribute, now)
    return None if isinstance(flags, Invalid) else flags


def _wet_minutes(attributes: Mapping[str, Any], attribute: str, now: datetime) -> tuple[bool, ...] | Invalid:
    series = rain_series(attributes, attribute)
    if series is None:
        return Invalid(f"rain data missing: no usable {attribute!r} attribute")
    age = now - series[0][0]
    if age > RAIN_MAX_AGE:
        # No age in the text: it would change every minute and the reason log would repeat it each time.
        return Invalid(f"rain data stale (more than {int(RAIN_MAX_AGE.total_seconds() // 60)} min old)")
    step = resolution(attributes)
    # The feed must reach RAIN_MINUTES from its first point: a minutely feed's last point is 59 minutes out, a coarse
    # feed's last bucket ends 15 minutes after its start.
    if series[-1][0] - series[0][0] + step * MINUTE < RAIN_MINUTES * MINUTE:
        return Invalid(f"rain data short: fewer than {RAIN_MINUTES} minutes in {attribute!r}")
    window = rain_window(series, now, step)
    if window.known == 0:
        return Invalid(f"rain data has a gap at the current minute in {attribute!r}")
    return tuple(is_wet(mm, step) for mm in window.mm[:window.known])


def _rain_verdict(attributes: Mapping[str, Any], attribute: str, now: datetime) -> Verdict:
    flags = _wet_minutes(attributes, attribute, now)
    return flags if isinstance(flags, Invalid) else Valid(any(flags))


def _score(_: ScoreTemplate, entity: EntityData, now: datetime) -> Verdict:
    """Active while the game is live, or while a final is still being shown: only the built-in source sets
    `show_final` (a real bool), so a Home Assistant entity's final is never active by default."""
    if entity.state == SCORE_NO_GAME_STATE:
        return Valid(False, drawable=False)
    missing = [name for name in SCORE_REQUIRED if entity.attributes.get(name) is None]
    if missing:
        return Invalid(f"score data missing: no {missing[0]!r} attribute")
    lingering_final = entity.state == SCORE_FINAL_STATE and entity.attributes.get("show_final") is True
    return Valid(entity.state == SCORE_LIVE_STATE or lingering_final)


def _alert(template: AlertTemplate, entity: EntityData, now: datetime) -> Verdict:
    if "alerts" not in entity.attributes:
        return Invalid("alert data missing: no 'alerts' attribute")
    shown = has_qualifying(entity.attributes, template.min_severity, now)
    if shown is None:
        return Invalid("alert data malformed: the 'alerts' attribute is not a list of alerts")
    return Valid(shown, drawable=shown)


def _now_playing(_: NowPlayingTemplate, entity: EntityData, now: datetime) -> Verdict:
    """Active while playing or paused. With no title there is nothing to name, so nothing draws at all."""
    title = entity.attributes.get("title")
    named = isinstance(title, str) and bool(title.strip())
    return Valid(entity.state in NOW_PLAYING_STATES, drawable=named)


def _calendar(template: CalendarTemplate, entity: EntityData, now: datetime) -> Verdict:
    """Active inside an event's window; with no event in it there is nothing to draw, whatever `active_when` says."""
    shown = next_up(entity.attributes, now, template.lead_min) is not None
    return Valid(shown, drawable=shown)


def _text(template: TextTemplate, entity: EntityData, now: datetime) -> Verdict:
    return Valid(True)


_PROBES: dict[str, Callable[[Any, EntityData, datetime], Verdict]] = {
    "rain": _rain, "score": _score, "text": _text, "alert": _alert, "now_playing": _now_playing,
    "calendar": _calendar,
}


def probe(activity: Activity, entity: EntityData, now: datetime) -> Verdict:
    return _PROBES[activity.template.type](activity.template, entity, now)
