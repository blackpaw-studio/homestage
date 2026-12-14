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
from director.activities.probe import (
    COARSE_STEP_MIN, RAIN_MINUTES, RAIN_THRESHOLD_MM, RainWindow, is_wet, rain_series, rain_window, resolution,
)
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
    start_at: str | None = None  # coarse feeds: the wall clock of the first wet bucket (None while raining or dry)
    stop_at: str | None = None  # coarse feeds: the wall clock of the first dry bucket after the rain now
    all_hour: bool = False  # coarse feeds: it rains through the whole hour the feed covers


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


def coarse_facts(series: Sequence[tuple[datetime, float]], now: datetime, tz: tzinfo) -> RainFacts:
    """What the headline says about a 15-minute feed: buckets, not minutes. Times are bucket starts on the feed's own
    grid, so "around 2:45" never claims more precision than the data has. Only buckets inside what the feed
    covers count."""
    step = timedelta(minutes=COARSE_STEP_MIN)
    window = rain_window(series, now, COARSE_STEP_MIN)
    first = now.replace(second=0, microsecond=0)
    known_end = first + timedelta(minutes=window.known)
    buckets = [(at, mm) for at, mm in series if at + step > now and at < known_end]
    if not buckets:
        return RainFacts(None, None, window.known, band_name(0), None)
    wet = [i for i, (_, mm) in enumerate(buckets) if is_wet(mm, COARSE_STEP_MIN)]
    if not wet:
        return RainFacts(None, None, window.known, band_name(0), None)
    raining = wet[0] == 0 and buckets[0][0] <= now
    stop = next((i for i in range(wet[0], len(buckets)) if not is_wet(buckets[i][1], COARSE_STEP_MIN)), None)

    def minutes_until(i: int) -> int:
        return max(0, int((buckets[i][0] - first).total_seconds() // 60))

    peak = max(range(len(buckets)), key=lambda i: buckets[i][1])
    level = band_name(buckets[peak][1])
    # The peak is only worth a time when it is later than where the rain starts (or, while raining, than the band now).
    first_band = band_name(buckets[0][1]) if raining else None
    peak_at = None if peak == wet[0] or level == first_band else wall_clock(buckets[peak][0], tz)
    if raining:
        stop_at = None if stop is None else wall_clock(buckets[stop][0], tz)
        return RainFacts(0, None if stop is None else minutes_until(stop), window.known, level, peak_at,
                         None, stop_at, stop is None and window.known >= RAIN_MINUTES)
    return RainFacts(minutes_until(wet[0]), None, window.known, level, peak_at, wall_clock(buckets[wet[0]][0], tz))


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


def coarse_heads(facts: RainFacts) -> Heads:
    """The titles for a 15-minute feed: a time on the grid, never a countdown."""
    if facts.start is None:
        dry = f"Dry for {_span(facts.known)}"
        return Heads(dry, dry, dry)
    if facts.start > 0:
        return Heads(f"Rain around {facts.start_at}", f"Rain around {facts.start_at}", f"Around {facts.start_at}")
    if facts.stop_at is None:
        return Heads("Raining now", "Raining now", "Raining")
    return Heads(f"Raining now, til {facts.stop_at}", f"Raining til {facts.stop_at}", f"Til {facts.stop_at}")


def body(facts: RainFacts) -> tuple[tuple[str, str], ...]:
    """The intensity line as (text, colour) runs: the band word in its colour, then "now" or "by 9:45"."""
    if facts.start is None:
        return ((DRY_BODY, SECONDARY),)
    when = " now" if facts.peak_at is None else f" by {facts.peak_at}"
    return ((facts.level, BAND_HUES[facts.level]), (when, SECONDARY))


def coarse_body(facts: RainFacts) -> tuple[tuple[str, str], ...]:
    """The intensity line for a 15-minute feed: the band alone, "by 9:45" when a later bucket peaks, or "all hour"
    when it rains through everything the feed covers."""
    if facts.start is None:
        return ((DRY_BODY, SECONDARY),)
    when = f" by {facts.peak_at}" if facts.peak_at is not None else " all hour" if facts.all_hour else ""
    return ((facts.level, BAND_HUES[facts.level]), *(((when, SECONDARY),) if when else ()))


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


@dataclass(frozen=True)
class Reading:
    """What the entity says, read once: the minutes to chart, what the headline says, and the feed's step."""

    window: RainWindow
    facts: RainFacts
    step: int

    @property
    def titles(self) -> Heads:
        return coarse_heads(self.facts) if self.step > 1 else heads(self.facts)

    @property
    def lines(self) -> tuple[tuple[str, str], ...]:
        return coarse_body(self.facts) if self.step > 1 else body(self.facts)

    @property
    def stepped(self) -> bool:
        return self.step > 1


def _read(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo) -> Reading:
    """The next hour from the entity's forecast, minutes (or, for a coarse feed, buckets) below the wet threshold
    counted dry."""
    template = activity.template
    assert isinstance(template, RainTemplate)
    series = rain_series(entity.attributes, template.attribute) or ()
    step = resolution(entity.attributes)
    raw = rain_window(series, now, step)
    window = RainWindow(tuple(v if is_wet(v, step) else 0.0 for v in raw.mm), raw.known)
    facts = coarse_facts(series, now, tz) if step > 1 else rain_facts(window, now, tz)
    return Reading(window, facts, step)


def content(activity: Activity, entity: EntityData, geo: Geometry, now: datetime, tz: tzinfo, _logos: Logos) -> Content:
    reading = _read(activity, entity, now, tz)
    window = reading.window
    lines = reading.lines
    b1, b2 = geo.lines()
    layout = plan(reading.titles, lines, geo)
    prims = list(cloud_rain(geo.x0 + EDGE + SYMBOL / 2, geo.cy, SYMBOL, LABEL, BLUE)) if layout.symbol else []
    prims.append(T(layout.tx, b1, TITLE, SEMIBOLD, LABEL, layout.head))
    x = layout.tx
    for text, colour in lines:
        prims.append(T(x, b2, BODY, SEMIBOLD, colour, text))
        x += measure(text, BODY, SEMIBOLD)
    if layout.chart_x1 - layout.chart_x0 >= MIN_CHART:
        # The area spans the headline's cap-to-cap block; the axis labels sit on the body's baseline.
        prims += chart(window.mm, layout.chart_x0, layout.chart_x1, b1 - cap(TITLE),
                       b2 - cap(CAPTION) - AXIS_LIFT, b2, window.known, reading.stepped).prims
    return Content(tuple(prims), ACCENT, KEYLINE_ALPHA)


# ---- two at once -------------------------------------------------------------------------------------------------

PAIR_CHART_GAP = 24  # the pair's text → chart


def pair(activity: Activity, entity: EntityData, now: datetime, tz: tzinfo, _logos: Logos) -> PairPrimary:
    """The terse headline over the band word in its colour; the chart from what the row has to spare (at least
    MIN_CHART). The essentials are the two lines; the chart's natural width is CHART_LONG."""
    reading = _read(activity, entity, now, tz)
    window = reading.window
    head = reading.titles.terse
    line, colour = reading.lines[0]
    text_w = max(measure(head, P_TITLE, SEMIBOLD), measure(line, P_BODY, SEMIBOLD))
    need = 2 * P_EDGE + text_w

    def draw(geo: Geometry) -> Content:
        b1, b2 = geo.lines(P_TITLE, P_BODY)
        x = geo.x0 + P_EDGE
        prims = [T(x, b1, P_TITLE, SEMIBOLD, LABEL, head), T(x, b2, P_BODY, SEMIBOLD, colour, line)]
        x0, x1 = x + text_w + PAIR_CHART_GAP, geo.x1 - P_EDGE
        if x1 - x0 >= MIN_CHART:
            prims += chart(window.mm, x0, x1, b1 - cap(P_TITLE), b2 - cap(CAPTION) - AXIS_LIFT, b2,
                           window.known, reading.stepped).prims
        return Content(tuple(prims), ACCENT, COMPACT_KEYLINE_ALPHA)

    charted = need + PAIR_CHART_GAP
    return PairPrimary(need, need, draw, ((charted + MIN_CHART, charted + CHART_LONG),))


def coarse_compact_values(facts: RainFacts) -> tuple[str, ...]:
    """The compact's values for a 15-minute feed: "2:45" before the rain; "til 3:30" → "3:30" while it rains and
    stops within what the feed knows; the band word while it rains all hour; nothing when it is dry."""
    if facts.start is None:
        return ()
    if facts.start > 0:
        return (facts.start_at,)
    if facts.stop_at is None:
        return (facts.level,)
    return f"til {facts.stop_at}", facts.stop_at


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
    reading = _read(activity, entity, now, tz)
    values = coarse_compact_values(reading.facts) if reading.stepped else compact_values(reading.facts, now, tz)
    return glyph_tiers("cloud_rain", ACCENT, values)
