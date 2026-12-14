"""The alert template: a warning triangle in the severity's colour, then the top alert's event over when it runs.

The top alert is the most severe one at or above the activity's floor; when more qualify the title ends in " +N",
which stays visible when the event is ellipsized. The subtitle is "from 6 PM" before the alert begins and "until
4 AM" while it runs, with the weekday when the time is not today (in the home zone), and none without an end.
"""

from __future__ import annotations

from datetime import datetime, tzinfo

from director.activities.alerts import Alert, alert_list, qualifying, top
from director.activities.logos import Logos
from director.activities.model import Activity, AlertTemplate
from director.card.fonts import SEMIBOLD
from director.card.format import short_time
from director.card.header.glyphs import symbol_prims
from director.card.header.island import Content, Geometry
from director.card.header.shapes import T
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


def content(activity: Activity, entity, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos) -> Content:
    template = activity.template
    assert isinstance(template, AlertTemplate)
    shown = qualifying(alert_list(entity.attributes) or (), template.min_severity, now)
    alert = top(shown)
    if alert is None:
        raise ValueError("no alert at or above the floor")
    accent = ACCENTS[alert.severity]
    b1, b2 = geo.lines()
    tx = geo.x0 + EDGE + SYMBOL + SYMBOL_GAP
    width = geo.x1 - EDGE - tx
    more = f" +{len(shown) - 1}" if len(shown) > 1 else ""
    title = ellipsize(alert.event, TITLE, SEMIBOLD, width - measure(more, TITLE, SEMIBOLD)) + more
    detail = ellipsize(subtitle(alert, now, tz), BODY, SEMIBOLD, width)
    symbol = symbol_prims("warning", geo.x0 + EDGE + SYMBOL / 2, geo.cy, SYMBOL, accent, ISLAND_FILL, LABEL, BLUE)
    texts = [T(tx, b1, TITLE, SEMIBOLD, LABEL, title)]
    if detail:
        texts.append(T(tx, b2, BODY, SEMIBOLD, SECONDARY, detail))
    return Content((*symbol, *texts), accent, KEYLINE_ALPHA)
