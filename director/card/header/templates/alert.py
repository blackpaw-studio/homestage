"""The alert template: a warning triangle in the severity's colour, then an alert's event over when it runs.

The alerts are those at or above the activity's floor, in `alerts.ordered`'s order. When there are several they take
turns (`activities/alert_rotation.py`) and the title ends in the shown one's place, "2/3", which stays visible when
the event is ellipsized. The compact pill always shows the first. The subtitle is "from 6 PM" before the alert
begins and "until 4 AM" while it runs, with the weekday when the time is not today (in the home zone), and none
without an end.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, tzinfo

from director.activities.alert_rotation import AlertTurn
from director.activities.alerts import Alert, alert_list, ordered, qualifying
from director.activities.logos import Logos
from director.activities.model import Activity, AlertTemplate
from director.card.fonts import SEMIBOLD
from director.card.format import short_time
from director.card.header.glyphs import symbol_prims
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.shapes import T
from director.card.header.templates.forms import glyph_tiers, two_lines
from director.card.header.tokens import (
    BLUE, BODY, EDGE, ISLAND_FILL, LABEL, ORANGE, RED, SECONDARY, SYMBOL, SYMBOL_GAP, TITLE,
)
from director.card.header.type import ellipsize, measure
from director.card.layout import GOLD

KEYLINE_ALPHA = 0.40
ACCENTS = {"Extreme": RED, "Severe": RED, "Moderate": ORANGE, "Minor": GOLD, "Unknown": GOLD}


def _when(moment: datetime, now: datetime, tz: tzinfo) -> str:
    """"6 PM", or "Tue 6 PM" when that is not today in `tz`."""
    clock = short_time(moment, tz)
    if moment.astimezone(tz).date() == now.astimezone(tz).date():
        return clock
    return f"{moment.astimezone(tz).strftime('%a')} {clock}"


def subtitle(alert: Alert, now: datetime, tz: tzinfo) -> str:
    if alert.onset is not None and alert.onset > now:
        return f"from {_when(alert.onset, now, tz)}"
    return "" if alert.ends is None else f"until {_when(alert.ends, now, tz)}"


def takes_turns(activity: Activity, entity, now: datetime) -> tuple[Alert, ...]:
    """The activity's alerts at or above its floor, in the order they are shown."""
    template = activity.template
    assert isinstance(template, AlertTemplate)
    return ordered(qualifying(alert_list(entity.attributes) or (), template.min_severity, now))


def _turn(activity: Activity, entity, now: datetime, turn: AlertTurn | None) -> AlertTurn:
    """`turn`, else the first alert's."""
    if turn is not None:
        return turn
    alerts = takes_turns(activity, entity, now)
    if not alerts:
        raise ValueError("no alert at or above the floor")
    return AlertTurn(alerts)


def _place(at: int, count: int) -> str:
    return f" {at + 1}/{count}" if count > 1 else ""


def content(activity: Activity, entity, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos,
            turn: AlertTurn | None = None) -> Content:
    turn = _turn(activity, entity, now, turn)
    alert = turn.shown
    accent = ACCENTS[alert.severity]
    b1, b2 = geo.lines()
    tx = geo.x0 + EDGE + SYMBOL + SYMBOL_GAP
    width = geo.x1 - EDGE - tx
    more = _place(turn.at, len(turn.alerts))
    title = ellipsize(alert.event, TITLE, SEMIBOLD, width - measure(more, TITLE, SEMIBOLD)) + more
    detail = ellipsize(subtitle(alert, now, tz), BODY, SEMIBOLD, width)
    symbol = symbol_prims("warning", geo.x0 + EDGE + SYMBOL / 2, geo.cy, SYMBOL, accent, ISLAND_FILL, LABEL, BLUE)
    texts = [T(tx, b1, TITLE, SEMIBOLD, LABEL, title)]
    if detail:
        texts.append(T(tx, b2, BODY, SEMIBOLD, SECONDARY, detail))
    return Content((*symbol, *texts), accent, KEYLINE_ALPHA)


# ---- two at once -------------------------------------------------------------------------------------------------

SIGNIFICANCE = ("Warning", "Watch", "Advisory", "Statement", "Emergency", "Alert", "Outlook")  # the triangle's colour carries it
SHORT = {"Winter Storm": "Storm", "Winter Weather": "Winter", "High Wind": "Wind", "Flash Flood": "Flood",
         "Coastal Flood": "Flood", "Excessive Heat": "Heat", "Dense Fog": "Fog", "Ice Storm": "Ice",
         "Lake Effect Snow": "Snow", "Wind Chill": "Cold", "Extreme Cold": "Cold", "Red Flag": "Fire",
         "Severe Thunderstorm": "T-storm", "Tropical Storm": "Tropical", "Air Quality": "Air",
         "Special Weather": "Weather", "Rip Current": "Rip", "Small Craft": "Marine", "Fire Weather": "Fire",
         "Cold Weather": "Cold", "Severe Weather": "Severe", "Hurricane Local": "Hurricane", "Hydrologic": "Flood"}


def short_hazard(event: str) -> str:
    """The hazard in a word for the compact: the significance word dropped, then a small table, else the hazard's
    last word ("Winter Storm Warning" → "Storm", "Tornado Warning" → "Tornado")."""
    hazard = event.strip()
    for word in SIGNIFICANCE:
        hazard = hazard.removesuffix(" " + word)
    words = hazard.split()
    return SHORT.get(hazard, words[-1] if words else hazard)


def pair(activity: Activity, entity, now: datetime, tz: tzinfo, _logos: Logos,
         turn: AlertTurn | None = None) -> PairPrimary:
    """The triangle in the severity's colour, then the event (and its place) over when it runs. The title is never
    cut to make room for the compact; it still ellipsizes when it cannot fit even alone, like the lone island's.
    As wide as the widest of the alerts that take turns, so the capsules hold still from one to the next."""
    turn = _turn(activity, entity, now, turn)
    forms = tuple(two_lines(a.event, subtitle(a, now, tz), ACCENTS[a.severity], KEYLINE_ALPHA, "warning",
                            cut=False, more=_place(i, len(turn.alerts)))
                  for i, a in enumerate(turn.alerts))
    return replace(forms[turn.at], need=max(f.need for f in forms), floor=max(f.floor for f in forms))


def compact(activity: Activity, entity, now: datetime, _tz: tzinfo, _logos: Logos) -> tuple[CompactTier, ...]:
    """The triangle in the severity's colour and the short hazard of the first alert, then the triangle alone."""
    alert = _turn(activity, entity, now, None).shown
    return glyph_tiers("warning", ACCENTS[alert.severity], (short_hazard(alert.event),))
