"""What a progress card says: the end moment, how far along it is, and the formatted lines.

Pure: the card, a HA view and "now" in; `ProgressContent` (already formatted strings) out, or
None when the end field gives no moment, so the card falls back to the info layout. The end is
a timestamp, or a number of minutes left read from `now`.

`panel_content` is the same card as the live-video panel says it. It is never None: the video
plays on, so without an end the panel keeps what it has (title, details, a percent's bar).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from director.card.format import clock_time, field_value, instant, minutes_left, percent_value, span, wall_clock
from director.card.render import HaView
from director.rules import Card

MINUS = "−"
DONE_TEXT = "Done"
SECONDS_PER_MIN = 60


@dataclass(frozen=True)
class ProgressContent:
    clock: str  # "7:30"
    title: str  # the card's title, grey, alone at the left margin
    hero: str  # "Done 7:48 PM": the end field's label, then the end as a local time
    details: tuple[str, ...]  # formatted, hidden values dropped; at most 3
    fraction: float | None  # 0..1, None when neither percent nor start gives one (no bar)
    elapsed: str | None  # "32 min", under the bar's left; None without a fraction
    remaining: str  # "−18 min", or "Done"
    done: bool


@dataclass(frozen=True)
class PanelContent:
    clock: str
    title: str
    hero: str | None  # "Done 2:14 PM"; None without an end
    details: tuple[str, ...]  # the first sits after the title, the rest on the bottom row
    fraction: float | None  # None: no bar
    percent: str | None  # "38%": the percent field, else the fraction; gold at the top right
    remaining: str | None  # "−1 h 58 min" or "Done"; None without an end


def panel_content(card: Card, ha: HaView, now: datetime, tz: tzinfo) -> PanelContent:
    roles = card.progress
    if roles is None:
        raise ValueError("a panel needs a progress card")

    def entity(i: int):
        return ha.entity(card.fields[i].entity_id), card.fields[i].attribute

    details = tuple(v for i in roles.details if (v := field_value(*entity(i), now, tz)) is not None)
    full = progress_content(card, ha, now, tz)
    if full is not None:
        fraction = full.fraction
        hero, remaining = full.hero, full.remaining
    else:
        percent = percent_value(*entity(roles.percent)) if roles.percent is not None else None
        fraction, hero, remaining = None if percent is None else percent / 100, None, None
    return PanelContent(clock=wall_clock(now, tz), title=card.title, hero=hero, details=details, fraction=fraction,
                        percent=None if fraction is None else f"{round(fraction * 100)}%", remaining=remaining)


def progress_content(card: Card, ha: HaView, now: datetime, tz: tzinfo) -> ProgressContent | None:
    roles = card.progress
    if roles is None:
        return None

    def entity(i: int):
        return ha.entity(card.fields[i].entity_id), card.fields[i].attribute

    end = _end(*entity(roles.end), now)
    if end is None:
        return None
    done = end <= now
    # Minutes left at 0 say the cycle is over, not when it ended: that moment is "now" on every render.
    moment_known = instant(*entity(roles.end)) is not None or not done
    start = instant(*entity(roles.start)) if roles.start is not None else None
    percent = percent_value(*entity(roles.percent)) if roles.percent is not None else None
    fraction = _fraction(now, start, end, percent)
    details = tuple(v for i in roles.details if (v := field_value(*entity(i), now, tz)) is not None)
    return ProgressContent(
        clock=wall_clock(now, tz),
        title=card.title,
        hero=card.fields[roles.end].label + (f" {clock_time(end, tz)}" if moment_known else ""),
        details=details,
        fraction=1.0 if done else fraction,
        elapsed=_elapsed(now, start, end, percent, done) if (done or fraction is not None) else None,
        remaining=DONE_TEXT if done else f"{MINUS}{span(math.ceil((end - now).total_seconds() / 60) * 60)}",
        done=done,
    )


def _end(entity, attribute, now: datetime) -> datetime | None:
    moment = instant(entity, attribute)
    if moment is not None:
        return moment
    minutes = minutes_left(entity, attribute)
    return None if minutes is None else now + timedelta(minutes=minutes)


def _fraction(now: datetime, start: datetime | None, end: datetime, percent: float | None) -> float | None:
    if percent is not None:
        return percent / 100
    if start is None or start >= end:
        return None
    return min(1.0, max(0.0, (now - start) / (end - start)))


def _elapsed(now: datetime, start: datetime | None, end: datetime, percent: float | None, done: bool) -> str | None:
    """Rounded down to whole minutes: from the start (the whole cycle once done), else from the percent."""
    if percent is not None and not done:
        if percent >= 100:
            return None
        seconds = (end - now).total_seconds() * percent / (100 - percent)
    elif start is not None and start < end:
        seconds = (min(now, end) - start).total_seconds()
    else:
        return None
    return span(max(0.0, seconds) // SECONDS_PER_MIN * SECONDS_PER_MIN)
