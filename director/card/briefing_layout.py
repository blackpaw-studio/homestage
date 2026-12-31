"""The briefing card's layout, in the 1088 px frame.

Pure: `BriefingContent` in, a flat tuple of `Text` and `Art` ops out; the renderer scales and rounds once. The number
of events left picks one of three densities. With none the weather is wide open, with up to three a small chart
stands beside the next three days, and with more the days take one line. Margins and type sizes are the agenda
card's. Gold is only on "Today", blue is rain, orange is bad air or strong sun.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import product

from director.card.agenda_layout import (
    BOTTOM, CAP, HERO, MARGIN, MORE_NUDGE, OPTICAL_CENTRE, OPTICAL_X, RIGHT, ROW, SMALL, TIME_GAP, TOP, WIDTH,
)
from director.card.briefing_chart import Plot, chart
from director.card.briefing_icons import icon, icon_box, sun_mark, sun_mark_box
from director.card.briefing_state import BriefingContent, Chart, Now, Outlook, Reading, Row
from director.card.delivery_layout import BOLD, SEMIBOLD
from director.card.header.shapes import Prim
from director.card.header.tokens import BLUE, ORANGE
from director.card.layout import ELLIPSIS, GOLD, TEXT, TEXT2, Measure, Text, ellipsize

CAP_ROW, CAP_SMALL, CAP_HERO = ROW * CAP, SMALL * CAP, HERO * CAP
FEW_EVENTS = 3  # up to this many are all listed, under a chart
SHOWN_OF_MANY = 4
ROW_PITCH = 74
SMALL_PITCH = 58
LABEL_GAP = 24  # the least space between two labels on one line
JOIN = " · "

HEAD_ICON, HEAD_ICON_GAP, HEAD_TEXT_GAP = 108, 24, 32
DATE_TO_TEMP, TEMP_TO_SUMMARY = 38, 40

SLOT_W = 356  # the regular band's left slot: a small chart, or the air and UV readings
SLOT_GAP = 40  # the least space between that slot and the days
DAY_PITCH, DAY_INSET = 166, 70  # one forecast column, and the last one's centre from the right margin
DAY_ICON, DAY_GAP, HIGH_LOW_GAP = 60, 20, 12
COLUMN_GAP = 20  # the least space between two columns' numbers
READING_PITCH = 212
READING_GAP = 32

WIDE_CHART_H = 112
WIDE_ICON, WIDE_TEXT_X = 68, 84
MARK, MARK_GAP = 44, 12


@dataclass(frozen=True)
class Art:
    """A picture in its own box. The prims are in the box's coordinates, so the same icon is the same picture
    wherever it stands."""

    x: float
    y: float
    w: float
    h: float
    prims: tuple[Prim, ...]


Op = Text | Art
Block = tuple[list[Op], float]  # what was placed, and its bottom
Run = tuple[str, str]  # (text, colour)
Range = tuple[float, float]


@dataclass(frozen=True)
class LineStyle:
    """How tightly the one-line forecast is set. An icon of 0 is left out."""

    icon: float
    icon_gap: float
    high_low_gap: float


LINE_STYLES = (LineStyle(58, 14, 10), LineStyle(50, 11, 8), LineStyle(0, 5, 8))
LINE_BLOCK_GAP = 20  # the least space between two days
LINE_H = 58


@dataclass(frozen=True)
class Spacing:
    """The gaps above the wide chart, the wide forecast and tomorrow's event."""

    chart: float
    days: float
    tomorrow: float


OPEN, OPEN_WITH_EXTRAS = Spacing(54, 60, 64), Spacing(46, 52, 56)


def layout_briefing(c: BriefingContent, measure: Measure) -> tuple[Op, ...]:
    density = _open if not c.events else _regular if len(c.events) <= FEW_EVENTS else _tight
    return _centred(*density(c, measure))


# ---- the three densities ------------------------------------------------------------------------------------

def _open(c: BriefingContent, measure: Measure) -> Block:
    extras = joined_line([_game(g) for g in c.games], c.home, measure)
    gaps = OPEN_WITH_EXTRAS if extras else OPEN
    ops, bottom = _head(c, measure, with_readings=True)
    if c.chart is not None:
        ops, bottom = _then(ops, _wide_chart(c.chart, bottom + gaps.chart, measure))
    if c.days:
        ops, bottom = _then(ops, _wide_days(c.days, bottom + gaps.days, measure))
    if c.tomorrow is not None:
        ops, bottom = _then(ops, _row(c.tomorrow, bottom + gaps.tomorrow, measure))
    if extras:
        ops, bottom = _then(ops, _small(extras, bottom + ROW_PITCH - CAP_ROW + MORE_NUDGE))
    return ops, bottom


def _regular(c: BriefingContent, measure: Measure) -> Block:
    ops, bottom = _head(c, measure, with_readings=False)
    if c.days or c.chart is not None:
        ops, bottom = _then(ops, _band(c, bottom + 46, measure))
    free = (c.tomorrow,) if c.tomorrow is not None and len(c.events) < FEW_EVENTS else ()
    ops, bottom = _then(ops, _rows((*c.events, *free), bottom + 54, measure))
    extras = joined_line([_game(g) for g in c.games], c.home, measure)
    if extras:
        ops, bottom = _then(ops, _small(extras, bottom + ROW_PITCH - CAP_ROW + MORE_NUDGE))
    return ops, bottom


def _tight(c: BriefingContent, measure: Measure) -> Block:
    ops, bottom = _head(c, measure, with_readings=True)
    if c.days:
        ops, bottom = _then(ops, _line_of_days(c.days, bottom + 40, measure))
    ops, bottom = _then(ops, _rows(c.events[:SHOWN_OF_MANY], bottom + 48, measure))
    lines = (_rest_line(len(c.events) - SHOWN_OF_MANY, c.games, measure), joined_line((), c.home, measure))
    y = bottom + ROW_PITCH - CAP_ROW + MORE_NUDGE
    for i, line in enumerate(line for line in lines if line):
        ops, bottom = _then(ops, _small(line, y + i * SMALL_PITCH))
    return ops, bottom


# ---- the head -----------------------------------------------------------------------------------------------

def _head(c: BriefingContent, measure: Measure, with_readings: bool) -> Block:
    """The date, the weather now and the summary. `with_readings` puts bad air and UV beside the temperature."""
    ops: list[Op] = _runs(MARGIN, TOP, (("Today", GOLD), (f"{JOIN}{c.date}", TEXT2)), measure)
    bottom = TOP + CAP_SMALL
    if c.now is not None:
        ops, bottom = _then(ops, _weather(c, c.now, bottom + DATE_TO_TEMP, measure, with_readings))
    elif c.air or c.uv:
        y = bottom + DATE_TO_TEMP
        ops, bottom = _then(ops, (_runs(MARGIN, y, _readings(c, WIDTH, measure), measure), y + CAP_SMALL))
    if c.summary:
        y = bottom + TEMP_TO_SUMMARY
        line = next((s for s in c.summary if measure(s, ROW, SEMIBOLD) <= WIDTH), c.summary[-1])
        ops, bottom = _then(ops, ([_text(MARGIN, y, ROW, cut(line, ROW, WIDTH, measure))], y + CAP_ROW))
    return ops, bottom


def _weather(c: BriefingContent, now: Now, y: float, measure: Measure, with_readings: bool) -> Block:
    temp = f"{now.temp}°"
    x = MARGIN - HERO * OPTICAL_X
    ops: list[Op] = [Text(x, y + CAP_HERO, HERO, BOLD, TEXT, temp)]
    x += measure(temp, HERO, BOLD)
    if now.icon is not None:
        ops.append(_icon(now.icon, x + HEAD_ICON_GAP + HEAD_ICON / 2, y + CAP_HERO / 2, HEAD_ICON))
        x += HEAD_ICON_GAP + HEAD_ICON
    x += HEAD_TEXT_GAP
    first, second = _beside(c, now, with_readings, RIGHT - x, measure)
    return [*ops, *_runs(x, y, first, measure), *_runs(x, y + CAP_HERO - CAP_SMALL, second, measure)], y + CAP_HERO


def _beside(c: BriefingContent, now: Now, with_readings: bool, room: float,
            measure: Measure) -> tuple[Sequence[Run], Sequence[Run]]:
    """The two lines beside the temperature. What is too wide loses the words "High" and "Low", then the condition,
    never a number."""
    rain = ((f"{now.rain_pct}% {now.rain_word}", BLUE),) if now.rain_pct is not None else ()
    word = ((now.word, TEXT),) if now.word else ()
    sky = (*word, *(((", ", TEXT),) if word and rain else ()), *rain)
    named = ((f"High {now.high}°  Low {now.low}°", TEXT2),)
    bare = ((f"{now.high}°", TEXT), (f"  {now.low}°", TEXT2))
    if not (with_readings and (c.air or c.uv)):
        return _first_that_fits((sky, rain), room, measure), _first_that_fits((named, bare), room, measure)

    def line(left: Sequence[Run], right: Sequence[Run]) -> tuple[Run, ...]:
        return (*left, ("  ", TEXT), *right) if left else tuple(right)

    first = _first_that_fits((line(sky, named), line(sky, bare), line(rain, bare)), room, measure)
    return first, _readings(c, room, measure)


def _readings(c: BriefingContent, room: float, measure: Measure) -> Sequence[Run]:
    """Bad air and UV on one line, with as many of their words as fit."""
    def line(air_word: bool, uv_word: bool) -> tuple[Run, ...]:
        air = _reading("Air", c.air, air_word)
        uv = _reading("UV", c.uv, uv_word)
        return (*air, *((("  ", TEXT2),) if air and uv else ()), *uv)

    return _first_that_fits((line(True, True), line(False, True), line(False, False)), room, measure)


def _reading(label: str, reading: Reading | None, word: bool) -> tuple[Run, ...]:
    if reading is None:
        return ()
    return (f"{label} ", TEXT2), (f"{reading.value} {reading.word.lower()}" if word else reading.value, ORANGE)


# ---- the regular band ---------------------------------------------------------------------------------------

def _band(c: BriefingContent, y: float, measure: Measure) -> Block:
    """Left: the one thing about today's weather worth a picture. Right: the next three days."""
    bottom = y + CAP_SMALL + DAY_GAP + DAY_ICON + DAY_GAP + CAP_SMALL
    days, left = _day_columns(c.days, y, measure)
    room = min(SLOT_W, left - SLOT_GAP - MARGIN)
    if c.now is not None and (c.air or c.uv):
        return [*days, *_reading_columns(c, y, bottom, left - SLOT_GAP - MARGIN, measure)], bottom
    return [*days, *(_small_chart(c.chart, y, bottom, room, measure) if c.chart is not None else ())], bottom


def _day_columns(days: Sequence[Outlook], y: float, measure: Measure) -> tuple[list[Op], float]:
    """The columns, and the left edge of the first. They spread out when the numbers are wide."""
    widths = [_high_low_width(d, SMALL, HIGH_LOW_GAP, measure) for d in days]
    if not days:
        return [], RIGHT
    pitch = max(DAY_PITCH, max(widths) + COLUMN_GAP)
    last = RIGHT - max(DAY_INSET, widths[-1] / 2)
    ops: list[Op] = []
    for i, (day, width) in enumerate(zip(days, widths, strict=True)):
        cx = last - pitch * (len(days) - 1 - i)
        icon_y = y + CAP_SMALL + DAY_GAP
        ops.append(_text(cx, y, SMALL, day.name, TEXT2, "center"))
        ops += _day_icon(day, cx, icon_y + DAY_ICON / 2, DAY_ICON)
        ops += _high_low(day, cx - width / 2, icon_y + DAY_ICON + DAY_GAP, SMALL, HIGH_LOW_GAP, measure)
    return ops, last - pitch * (len(days) - 1) - max(widths[0], DAY_ICON) / 2


def _small_chart(c: Chart, y: float, bottom: float, w: float, measure: Measure) -> list[Op]:
    plot = Plot(MARGIN, MARGIN + w, y, bottom - CAP_SMALL - 18 - y, 5)
    noon, evening = (_centred_label(plot.hour_x(hour), bottom, s) for hour, s in ((12, "Noon"), (18, "6 PM")))
    return [_chart(c, plot), *_unless_near(noon, (_span(evening, measure),), measure), evening]


def _reading_columns(c: BriefingContent, y: float, bottom: float, room: float, measure: Measure) -> list[Op]:
    """Air and UV side by side: label, number, word. When they don't fit they close up, then lose a word, UV's
    first."""
    readings = [(label, r) for label, r in (("Air", c.air), ("UV", c.uv)) if r is not None]
    for worded, pitch in product(range(len(readings), -1, -1), (READING_PITCH, 0)):
        columns = [(label, r.value, r.word if i < worded else "") for i, (label, r) in enumerate(readings)]
        widths = [max(measure(label, SMALL, SEMIBOLD), measure(value, ROW, SEMIBOLD), measure(word, SMALL, SEMIBOLD))
                  for label, value, word in columns]
        starts = [0.0, max(pitch, widths[0] + READING_GAP)][:len(columns)]
        if starts[-1] + widths[-1] <= room:
            break
    value_y = y + CAP_SMALL + DAY_GAP + (DAY_ICON - CAP_ROW) / 2
    ops: list[Op] = []
    for x, (label, value, word) in zip(starts, columns, strict=True):
        ops += [_text(MARGIN + x, y, SMALL, label, TEXT2), _text(MARGIN + x, value_y, ROW, value, ORANGE)]
        ops += [_text(MARGIN + x, bottom - CAP_SMALL, SMALL, word)] if word else []
    return ops


# ---- the open band ------------------------------------------------------------------------------------------

def _wide_chart(c: Chart, y: float, measure: Measure) -> Block:
    """The full width, its axis marked by sunrise, noon and sunset. Noon gives way when they are close."""
    plot = Plot(MARGIN, RIGHT, y, WIDE_CHART_H, 6)
    base = plot.base + 26 + CAP_SMALL
    marks = [(sun, rising) for sun, rising in ((c.sunrise, True), (c.sunset, False)) if sun is not None]
    spans = _apart([_mark_span(plot.hour_x(hour), s, measure) for (hour, s), _ in marks])
    ops: list[Op] = [_chart(c, plot)]
    for (left, _), ((_, s), rising) in zip(spans, marks, strict=True):
        ops += [_sun_mark(left + MARK / 2, base, rising), Text(left + MARK + MARK_GAP, base, SMALL, SEMIBOLD, TEXT2, s)]
    return [*ops, *_unless_near(_centred_label(plot.hour_x(12), base, "Noon"), spans, measure)], base


def _mark_span(x: float, s: str, measure: Measure) -> Range:
    w = MARK + MARK_GAP + measure(s, SMALL, SEMIBOLD)
    left = min(max(x - w / 2, MARGIN), RIGHT - w)
    return left, left + w


def _apart(spans: list[Range]) -> list[Range]:
    """Sunrise's label and sunset's, pushed away from each other on a day too short for both."""
    if len(spans) < 2 or spans[0][1] + LABEL_GAP <= spans[1][0]:
        return spans
    middle = (spans[0][1] + spans[1][0]) / 2
    (a0, a1), (b0, b1) = spans
    right_edge, left_edge = middle - LABEL_GAP / 2, middle + LABEL_GAP / 2
    return [(right_edge - (a1 - a0), right_edge), (left_edge, left_edge + (b1 - b0))]


def _wide_days(days: Sequence[Outlook], y: float, measure: Measure) -> Block:
    """Columns on the left edge: the day, then its icon with the high and low beside it."""
    pitch = (WIDTH + LABEL_GAP) / 3
    room = pitch - LABEL_GAP - WIDE_TEXT_X
    size = ROW if all(_high_low_width(d, ROW, HIGH_LOW_GAP, measure) <= room for d in days) else SMALL
    middle = y + CAP_SMALL + LABEL_GAP + WIDE_ICON / 2
    ops: list[Op] = []
    for i, day in enumerate(days):
        x = MARGIN + i * pitch
        ops.append(_text(x, y, SMALL, day.name, TEXT2))
        ops += _day_icon(day, x + WIDE_ICON / 2, middle, WIDE_ICON)
        ops += _high_low(day, x + WIDE_TEXT_X, middle - size * CAP / 2, size, HIGH_LOW_GAP, measure)
    return ops, middle + WIDE_ICON / 2


# ---- the tight band -----------------------------------------------------------------------------------------

def _line_of_days(days: Sequence[Outlook], y: float, measure: Measure) -> Block:
    """The days on one line, in the loosest style that keeps them apart."""
    def widths(style: LineStyle) -> list[float]:
        return [measure(d.name, SMALL, SEMIBOLD) + 2 * style.icon_gap + style.icon
                + _high_low_width(d, SMALL, style.high_low_gap, measure) for d in days]

    def gap(style: LineStyle) -> float:
        return (WIDTH - sum(widths(style))) / max(1, len(days) - 1)

    style = next((s for s in LINE_STYLES if gap(s) >= LINE_BLOCK_GAP), LINE_STYLES[-1])
    middle = y + LINE_H / 2
    x, ops = float(MARGIN), []
    for day, width in zip(days, widths(style), strict=True):
        ops.append(_text(x, middle - CAP_SMALL / 2, SMALL, day.name, TEXT2))
        after = x + measure(day.name, SMALL, SEMIBOLD) + style.icon_gap
        ops += _day_icon(day, after + style.icon / 2, middle, style.icon) if style.icon else []
        ops += _high_low(day, after + style.icon + style.icon_gap, middle - CAP_SMALL / 2, SMALL, style.high_low_gap,
                         measure)
        x += width + gap(style)
    return ops, y + LINE_H


# ---- rows and lines -----------------------------------------------------------------------------------------

def _rows(rows: Sequence[Row], y: float, measure: Measure) -> Block:
    placed = [_row(row, y + i * ROW_PITCH, measure) for i, row in enumerate(rows)]
    return [op for ops, _ in placed for op in ops], placed[-1][1]


def _row(row: Row, y: float, measure: Measure) -> Block:
    room = WIDTH - measure(row.when, SMALL, SEMIBOLD) - TIME_GAP
    return [_text(MARGIN, y, ROW, cut(row.title, ROW, room, measure)),
            Text(RIGHT, y + CAP_ROW, SMALL, SEMIBOLD, TEXT2, row.when, "right")], y + CAP_ROW


def _small(line: str, y: float) -> Block:
    return [_text(MARGIN, y, SMALL, line, TEXT2)], y + CAP_SMALL


def _game(game: Row) -> str:
    return f"{game.title} {game.when}"


def _rest_line(left: int, games: Sequence[Row], measure: Measure) -> str:
    """What a crowded list leaves out: the other events, and the game or how many there are."""
    more = (f"{left} more today",) if left > 0 else ()
    if not games:
        return JOIN.join(more)
    if len(games) > 1:
        return JOIN.join((*more, f"{len(games)} games from {games[0].when}"))
    named = JOIN.join((*more, _game(games[0])))
    return named if measure(named, SMALL, SEMIBOLD) <= WIDTH else JOIN.join((*more, f"1 game at {games[0].when}"))


def joined_line(games: Iterable[str], home: Iterable[str], measure: Measure) -> str:
    """The games, then the home items, on one line. What doesn't fit is dropped whole: games first, from the end."""
    def fits(s: str) -> bool:
        return measure(s, SMALL, SEMIBOLD) <= WIDTH

    shown_games, shown_home = [g for g in games if fits(g)], [h for h in home if fits(h)]
    while not fits(JOIN.join((*shown_games, *shown_home))):
        shown_games, shown_home = (shown_games[:-1], shown_home) if shown_games else ([], shown_home[:-1])
    return JOIN.join((*shown_games, *shown_home))


def cut(s: str, size: float, w: float, measure: Measure) -> str:
    """`s` cut at a word break with an ellipsis when it is wider than `w`. Only a first word that is too wide by
    itself is cut inside."""
    if measure(s, size, SEMIBOLD) <= w:
        return s
    words = s.split()
    shorter = (" ".join(words[:n]).rstrip(",;:-–—·&( ") + ELLIPSIS for n in range(len(words) - 1, 0, -1))
    return next((t for t in shorter if t != ELLIPSIS and measure(t, size, SEMIBOLD) <= w),
                ellipsize(words[0], size, SEMIBOLD, w, measure))


# ---- placing ------------------------------------------------------------------------------------------------

def _text(x: float, cap_top: float, size: float, s: str, color: str = TEXT, align: str = "left") -> Text:
    return Text(x, cap_top + size * CAP, size, SEMIBOLD, color, s, align)


def _runs(x: float, cap_top: float, runs: Sequence[Run], measure: Measure) -> list[Op]:
    """Small text in several colours, end to end."""
    starts = [x + sum(measure(s, SMALL, SEMIBOLD) for s, _ in runs[:i]) for i in range(len(runs))]
    return [_text(start, cap_top, SMALL, s, color) for start, (s, color) in zip(starts, runs, strict=True)
            if s.strip()]


def _first_that_fits(lines: Sequence[Sequence[Run]], room: float, measure: Measure) -> Sequence[Run]:
    return next((line for line in lines if sum(measure(s, SMALL, SEMIBOLD) for s, _ in line) <= room), lines[-1])


def _high_low_width(day: Outlook, size: float, gap: float, measure: Measure) -> float:
    return measure(f"{day.high}°", size, SEMIBOLD) + gap + measure(f"{day.low}°", size, SEMIBOLD)


def _high_low(day: Outlook, x: float, cap_top: float, size: float, gap: float, measure: Measure) -> list[Op]:
    high = f"{day.high}°"
    return [_text(x, cap_top, size, high),
            _text(x + measure(high, size, SEMIBOLD) + gap, cap_top, size, f"{day.low}°", TEXT2)]


def _centred_label(x: float, base: float, s: str) -> Text:
    return Text(x, base, SMALL, SEMIBOLD, TEXT2, s, "center")


def _span(label: Text, measure: Measure) -> Range:
    half = measure(label.s, label.size, label.weight) / 2
    return label.x - half, label.x + half


def _unless_near(label: Text, others: Iterable[Range], measure: Measure) -> list[Op]:
    left, right = _span(label, measure)
    return [label] if all(right + LABEL_GAP <= a or b + LABEL_GAP <= left for a, b in others) else []


def _icon(name: str, cx: float, cy: float, s: float) -> Art:
    x, y, w, h = icon_box(cx, cy, s)
    return Art(x, y, w, h, tuple(icon(name, w / 2, h / 2, s)))


def _day_icon(day: Outlook, cx: float, cy: float, s: float) -> list[Op]:
    return [] if day.icon is None else [_icon(day.icon, cx, cy, s)]


def _sun_mark(cx: float, base: float, rising: bool) -> Art:
    x, y, w, h = sun_mark_box(cx, base, MARK)
    return Art(x, y, w, h, tuple(sun_mark(w / 2, base - y, MARK, rising)))


def _chart(c: Chart, plot: Plot) -> Art:
    x, y, w, h = plot.box
    pad = plot.halo / 2
    local = replace(plot, x0=pad, x1=w - pad, top=pad)
    return Art(x, y, w, h, tuple(chart(c.temps, c.bars, c.now, local)))


def _then(ops: list[Op], block: Block) -> Block:
    more, bottom = block
    return [*ops, *more], bottom


def _centred(ops: list[Op], bottom: float) -> tuple[Op, ...]:
    """The block moved down into the body area, sitting slightly above its middle."""
    dy = max(0.0, (BOTTOM - bottom) * OPTICAL_CENTRE)
    return tuple(replace(o, base=o.base + dy) if isinstance(o, Text) else replace(o, y=o.y + dy) for o in ops)
