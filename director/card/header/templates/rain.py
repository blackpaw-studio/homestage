"""The rain template: `Rain in 12 min` over `Heavy by 9:45` on the left, the next hour's intensity chart on the right.

The headline falls back until the chart keeps its width: `Rain starting in 12 min` + symbol, `Rain in 12 min` +
symbol, `Rain in 12 min`, `In 12 min`. The intensity line (the peak's band, in its colour, and when) always stays;
its band word doubles as the chart's legend.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from director.activities.logos import Logos
from director.activities.model import Activity, RainTemplate
from director.activities.probe import RAIN_MINUTES, RAIN_THRESHOLD_MM, RainWindow, rain_series, rain_window
from director.card.fonts import SEMIBOLD
from director.card.format import wall_clock
from director.card.header.glyphs import cloud_rain
from director.card.header.island import Content, Geometry
from director.card.header.pair import CompactTier, PairPrimary
from director.card.header.shapes import T
from director.card.header.templates.forms import COMPACT_KEYLINE_ALPHA, glyph_tiers
from director.card.header.templates.rain_chart import BAND_HUES, CAPTION, MIN_CHART, band_name, chart
from director.card.header.tokens import (
    BLUE, BODY, EDGE, LABEL, P_BODY, P_EDGE, P_TITLE, SECONDARY, SYMBOL, SYMBOL_GAP, TITLE,
)
from director.card.header.type import cap, measure
from director.ha import EntityData

ACCENT = BLUE
KEYLINE_ALPHA = 0.45
CHART_GAP = 32  # headline → chart
AXIS_LIFT = 12  # the axis labels' cap top → the chart's baseline
CHART_LONG, CHART_SYMBOL, CHART_MIN = 420, 300, 170  # the chart width each headline tier must leave
DRY_TITLE = "No rain in the next hour"  # a dry feed that covers the hour; a shorter one says how far it sees
DRY_BODY = "All clear"


@dataclass(frozen=True)
class RainFacts:
    start: int | None  # minutes until it starts (0: raining now); None: dry all hour
    stop: int | None  # while raining: minutes until it stops; None: it doesn't within the known minutes
    known: int  # minutes of the next hour the feed actually covers
    level: str  # the intensity band the line names: the peak's, or while raining the current one
    peak_at: str | None  # when the peak comes; None: the line says "now" (it is raining and no heavier band follows)


@dataclass(frozen=True)
class Heads:
    long: str
    short: str
    terse: str


def rain_facts(window: RainWindow, now: datetime, tz: tzinfo) -> RainFacts:
    """What the headline says about `window`. Only its known minutes count: a stop or an all-dry hour is claimed
    only when the feed shows it."""
    mm, known = window.mm[:window.known], window.known
    start = next((i for i, v in enumerate(mm) if v > RAIN_THRESHOLD_MM), None)
    if start is None:
        return RainFacts(None, None, known, band_name(0), None)
    stop = next((i for i in range(start, known) if mm[i] <= RAIN_THRESHOLD_MM), None)
    peak = max(range(known), key=lambda i: mm[i])
    at = wall_clock(now.replace(second=0, microsecond=0) + timedelta(minutes=peak), tz)
    level = band_name(mm[peak])
    if start == 0 and band_name(mm[0]) == level:  # raining already, and it gets no stronger a band
        return RainFacts(start, stop, known, level, None)
    return RainFacts(start, stop if start == 0 else None, known, level, at)


def _span(known: int) -> str:
    return "the next hour" if known >= RAIN_MINUTES else f"the next {known} min"


def heads(facts: RainFacts) -> Heads:
    """The long, short and terse titles: rain on the way, rain now and when it stops, or no rain."""
    if facts.start is None:
        dry = DRY_TITLE if facts.known >= RAIN_MINUTES else f"No rain for {_span(facts.known)}"
        return Heads(dry, dry, dry)
    if facts.start > 0:
        return Heads(f"Rain starting in {facts.start} min", f"Rain in {facts.start} min", f"In {facts.start} min")
    if facts.stop is None:
        whole = facts.known >= RAIN_MINUTES
        return Heads(f"Rain for {_span(facts.known)}", f"Rain for {_span(facts.known)}",
                     "Rain all hour" if whole else f"Rain for {facts.known} min")
    return Heads(f"Rain stopping in {facts.stop} min", f"Rain stopping in {facts.stop} min",
                 f"Stops in {facts.stop} min")


def body(facts: RainFacts) -> tuple[tuple[str, str], ...]:
    """The intensity line as (text, colour) runs: the band word in its colour, then "now" or "by 9:45"."""
    if facts.start is None:
        return ((DRY_BODY, SECONDARY),)
    when = " now" if facts.peak_at is None else f" by {facts.peak_at}"
    return ((facts.level, BAND_HUES[facts.level]), (when, SECONDARY))


@dataclass(frozen=True)
class Plan:
    """Which headline tier fits, and the room it leaves: `tx` is where the text starts, the chart spans x0..x1."""

    head: str
    symbol: bool
    tx: float
    chart_x0: float
    chart_x1: float


def plan(titles: Heads, lines: Sequence[tuple[str, str]], geo: Geometry) -> Plan:
    """The first tier that leaves the chart its width; the terse one when none does."""
    line_w = sum(measure(s, BODY, SEMIBOLD) for s, _ in lines)
    chart_x1 = geo.x1 - EDGE
    tiers = ((titles.long, True, CHART_LONG), (titles.short, True, CHART_SYMBOL), (titles.short, False, CHART_MIN),
             (titles.terse, False, 0))
    for head, symbol, need in tiers:
        tx = geo.x0 + EDGE + (SYMBOL + SYMBOL_GAP if symbol else 0)
        chart_x0 = tx + max(measure(head, TITLE, SEMIBOLD), line_w) + CHART_GAP
        if chart_x1 - chart_x0 >= need:
            break
    return Plan(head, symbol, tx, chart_x0, chart_x1)


def _window(activity: Activity, entity: EntityData, now: datetime) -> RainWindow:
    """The next hour from the entity's forecast, minutes at or under the threshold counted dry."""
    template = activity.template
    assert isinstance(template, RainTemplate)
    series = rain_series(entity.attributes, template.attribute) or ()
    raw = rain_window(series, now)
    return RainWindow(tuple(v if v > RAIN_THRESHOLD_MM else 0.0 for v in raw.mm), raw.known)


def content(activity: Activity, entity: EntityData, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos) -> Content:
    window = _window(activity, entity, now)
    facts = rain_facts(window, now, tz)
    lines = body(facts)
    b1, b2 = geo.lines()
    layout = plan(heads(facts), lines, geo)
    prims = list(cloud_rain(geo.x0 + EDGE + SYMBOL / 2, geo.cy, SYMBOL, LABEL, BLUE)) if layout.symbol else []
    prims.append(T(layout.tx, b1, TITLE, SEMIBOLD, LABEL, layout.head))
    x = layout.tx
    for text, colour in lines:
        prims.append(T(x, b2, BODY, SEMIBOLD, colour, text))
        x += measure(text, BODY, SEMIBOLD)
    if layout.chart_x1 - layout.chart_x0 >= MIN_CHART:
        # The area spans the headline's cap-to-cap block; the axis labels sit on the body's baseline.
        prims += chart(window.mm, layout.chart_x0, layout.chart_x1, b1 - cap(TITLE),
                       b2 - cap(CAPTION) - AXIS_LIFT, b2, window.known).prims
    return Content(tuple(prims), ACCENT, KEYLINE_ALPHA)


# ---- two at once -------------------------------------------------------------------------------------------------

PAIR_CHART_GAP = 24  # the pair's text → chart


def pair(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo, _logos: Logos) -> PairPrimary:
    """The terse headline over the band word in its colour; the chart from what the row has to spare (at least
    MIN_CHART). The essentials are the two lines; the chart's natural width is CHART_LONG."""
    window = _window(activity, entity, now)
    facts = rain_facts(window, now, tz)
    head = heads(facts).terse
    line, colour = body(facts)[0]
    text_w = max(measure(head, P_TITLE, SEMIBOLD), measure(line, P_BODY, SEMIBOLD))
    need = 2 * P_EDGE + text_w

    def draw(geo: Geometry) -> Content:
        b1, b2 = geo.lines(P_TITLE, P_BODY)
        x = geo.x0 + P_EDGE
        prims = [T(x, b1, P_TITLE, SEMIBOLD, LABEL, head), T(x, b2, P_BODY, SEMIBOLD, colour, line)]
        x0, x1 = x + text_w + PAIR_CHART_GAP, geo.x1 - P_EDGE
        if x1 - x0 >= MIN_CHART:
            prims += chart(window.mm, x0, x1, b1 - cap(P_TITLE), b2 - cap(CAPTION) - AXIS_LIFT, b2,
                           window.known).prims
        return Content(tuple(prims), ACCENT, COMPACT_KEYLINE_ALPHA)

    charted = need + PAIR_CHART_GAP
    return PairPrimary(need, need, draw, ((charted + MIN_CHART, charted + CHART_LONG),))


def compact_values(facts: RainFacts, now: datetime, tz: tzinfo) -> tuple[str, ...]:
    """The compact's values, richest first: "12 min" → "12m" before the rain; "til 9:45" → "9:45" while it rains
    and stops within what the feed knows; the band word while it rains all hour; nothing when it is dry."""
    if facts.start is None:
        return ()
    if facts.start > 0:
        return f"{facts.start} min", f"{facts.start}m"
    if facts.stop is None:
        return (facts.level,)
    stops = wall_clock(now.replace(second=0, microsecond=0) + timedelta(minutes=facts.stop), tz)
    return f"til {stops}", stops


def compact(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo,
            _logos: Logos) -> tuple[CompactTier, ...]:
    """The cloud and when the rain comes or goes, then the cloud alone."""
    facts = rain_facts(_window(activity, entity, now), now, tz)
    return glyph_tiers("cloud_rain", ACCENT, compact_values(facts, now, tz))
