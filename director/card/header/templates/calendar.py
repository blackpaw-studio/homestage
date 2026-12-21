"""The calendar template ("next up"): a calendar glyph in gold, then the event's title over its countdown.

The detail line reads "in 25 min · 3:15 PM" before the start and "Now · until 4:00 PM" for five minutes after it. The
lead of the line is gold at five minutes and under, and always at "Now". The compact beside another activity is the
glyph and "25 min" (or "Now"); the pair primary is the title over the whole line in grey.
"""

from __future__ import annotations

from datetime import datetime, tzinfo

from director.activities.calendar import SOON_MIN, SECONDS_PER_MIN, NextUp, next_up
from director.activities.logos import Logos
from director.activities.model import Activity, CalendarTemplate
from director.card.fonts import SEMIBOLD
from director.card.format import clock_time, span
from director.card.header.glyphs import symbol_prims
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.shapes import T
from director.card.header.templates.forms import glyph_tiers, two_lines
from director.card.header.tokens import BLUE, BODY, EDGE, ISLAND_FILL, LABEL, SECONDARY, SYMBOL, SYMBOL_GAP, TITLE
from director.card.header.type import ellipsize, measure
from director.card.layout import GOLD
from director.ha import EntityData

ACCENT = GOLD
KEYLINE_ALPHA = 0.40
SYMBOL_NAME = "calendar"
SEP = " · "


def _next(activity: Activity, entity: EntityData, now: datetime) -> NextUp:
    template = activity.template
    assert isinstance(template, CalendarTemplate)
    shown = next_up(entity.attributes, now, template.lead_min)
    if shown is None:  # the probe said it shows; a render a moment later may disagree, and a draw failure is logged
        raise ValueError("no event to show")
    return shown


def countdown(shown: NextUp) -> str:
    """"in 25 min", "in 1 h 15 min", or "Now"."""
    return "Now" if shown.minutes == 0 else f"in {span(shown.minutes * SECONDS_PER_MIN)}"


def _soon(shown: NextUp) -> bool:
    return shown.minutes <= SOON_MIN


def _tail(shown: NextUp, tz: tzinfo) -> str:
    """What follows the countdown: the start before it, the end once it has begun."""
    if shown.minutes == 0:
        return f"{SEP}until {clock_time(shown.end, tz)}"
    return f"{SEP}{clock_time(shown.start, tz)}"


def content(activity: Activity, entity: EntityData, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos) -> Content:
    shown = _next(activity, entity, now)
    b1, b2 = geo.lines()
    tx = geo.x0 + EDGE + SYMBOL + SYMBOL_GAP
    width = geo.x1 - EDGE - tx
    lead, tail = countdown(shown), _tail(shown, tz)
    glyph = symbol_prims(SYMBOL_NAME, geo.x0 + EDGE + SYMBOL / 2, geo.cy, SYMBOL, ACCENT, ISLAND_FILL, LABEL, BLUE)
    texts = [T(tx, b1, TITLE, SEMIBOLD, LABEL, ellipsize(shown.summary, TITLE, SEMIBOLD, width))]
    lead_shown = ellipsize(lead, BODY, SEMIBOLD, width)
    texts.append(T(tx, b2, BODY, SEMIBOLD, GOLD if _soon(shown) else LABEL, lead_shown))
    room = width - measure(lead_shown, BODY, SEMIBOLD)
    if lead_shown == lead and room > 0:
        texts.append(T(tx + measure(lead, BODY, SEMIBOLD), b2, BODY, SEMIBOLD, SECONDARY,
                       ellipsize(tail, BODY, SEMIBOLD, room)))
    return Content((*glyph, *texts), ACCENT, KEYLINE_ALPHA)


def pair(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo, _logos: Logos) -> PairPrimary:
    """Title over the countdown line, with no symbol."""
    shown = _next(activity, entity, now)
    return two_lines(shown.summary, f"{countdown(shown)}{_tail(shown, tz)}", ACCENT, KEYLINE_ALPHA)


def compact(activity: Activity, entity: EntityData, now: datetime, _tz: tzinfo,
            _logos: Logos) -> tuple[CompactTier, ...]:
    """The glyph and "25 min" (or "Now"), then the glyph alone."""
    shown = _next(activity, entity, now)
    value = "Now" if shown.minutes == 0 else span(shown.minutes * SECONDS_PER_MIN)
    return glyph_tiers(SYMBOL_NAME, ACCENT, (value,), GOLD if _soon(shown) else LABEL)
