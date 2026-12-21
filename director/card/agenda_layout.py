"""The agenda card's layout ("Up Next"), in the 1088 px frame.

Pure: `AgendaContent` (already formatted strings) in, a flat tuple of draw ops out; the renderer scales every number
by size / 1088 and rounds once. Three sizes, bold only on the hero title, one left edge, gold only on the status
word. The block sits under the shared header and is centred a touch above the middle of the space below it.
"""

from __future__ import annotations

from dataclasses import replace

from director.card.agenda_state import AgendaContent
from director.card.delivery_layout import BOLD, FRAME, SEMIBOLD
from director.card.layout import GOLD, TEXT, TEXT2, Measure, Text, ellipsize, wrap_lines

MARGIN = 96  # generous, and the single left edge
RIGHT = FRAME - MARGIN
WIDTH = FRAME - 2 * MARGIN
TOP = 214  # the first cap line, under the shared header
BOTTOM = FRAME - MARGIN
CAP = 0.73  # the face's cap height as a share of its size
HERO, HERO_WRAPPED, ROW, SMALL = 104, 88, 56, 40
HERO_LINES = 2
HERO_LINE_PITCH = 96
OPTICAL_X = 0.03  # the hero's big letters pulled left so their stem sits on the margin
DATE_TO_STATUS = 104
STATUS_TO_HERO = 28
HERO_TO_LIST = 96
ROW_PITCH = 96
MORE_NUDGE = 6
TIME_GAP = 32  # the least space between a row's title and its time
MAX_ROWS = 3  # timed rows after the hero
OPTICAL_CENTRE = 0.4  # the share of the free space put above the block: a touch above the middle
ALL_DAY = "All day"


def layout_agenda(c: AgendaContent, measure: Measure) -> tuple[Text, ...]:
    ops: list[Text] = [Text(MARGIN, _base(TOP, SMALL), SMALL, SEMIBOLD, TEXT2, c.date)]
    y = TOP + DATE_TO_STATUS
    if c.hero is not None:
        hero_ops, y = _hero(c, y, measure)
        ops += hero_ops
    ops += _list(c, y, measure)
    return _centred(ops)


def _base(cap_top: float, size: float) -> float:
    return cap_top + size * CAP


def _hero(c: AgendaContent, y: float, measure: Measure) -> tuple[list[Text], float]:
    hero = c.hero
    status_base = _base(y, SMALL)
    ops = [Text(MARGIN, status_base, SMALL, SEMIBOLD, GOLD, hero.status)]
    if hero.detail:
        ops.append(Text(MARGIN + measure(hero.status, SMALL, SEMIBOLD), status_base, SMALL, SEMIBOLD, TEXT2,
                        hero.detail))
    one_line = measure(hero.title, HERO, BOLD) <= WIDTH
    size = HERO if one_line else HERO_WRAPPED
    lines = [hero.title] if one_line else wrap_lines(hero.title, size, BOLD, WIDTH, measure, HERO_LINES)
    first = status_base + STATUS_TO_HERO + size * CAP
    ops += [Text(MARGIN - size * OPTICAL_X, first + i * HERO_LINE_PITCH, size, BOLD, TEXT, line)
            for i, line in enumerate(lines)]
    return ops, first + (len(lines) - 1) * HERO_LINE_PITCH + HERO_TO_LIST


def _list(c: AgendaContent, y: float, measure: Measure) -> list[Text]:
    """The all-day row, then as many of the next timed events as the space allows (at most MAX_ROWS), then how
    many more there are."""
    timed = c.rows[:MAX_ROWS]
    lead = 1 if c.all_day else 0
    count = _rows_that_fit(y, lead + len(timed), len(c.rows), lead)
    shown = timed[:max(0, count - lead)]
    ops: list[Text] = []
    if lead and count:
        ops += _row(_all_day_text(c.all_day, WIDTH - measure(ALL_DAY, SMALL, SEMIBOLD) - TIME_GAP, measure),
                    ALL_DAY, y, measure)
    for i, row in enumerate(shown):
        ops += _row(row.title, row.when, y + (lead + i) * ROW_PITCH, measure)
    more = len(c.rows) - len(shown)
    if more > 0:
        ops.append(Text(MARGIN, _base(y + count * ROW_PITCH + MORE_NUDGE, SMALL), SMALL, SEMIBOLD, TEXT2,
                        f"{more} more today"))
    return ops


def _rows_that_fit(y: float, wanted: int, timed_total: int, lead: int) -> int:
    """The most rows (of `wanted`) whose last line, and the "more" line if any timed event is left out, stay above
    the bottom margin."""
    for count in range(wanted, -1, -1):
        left_out = timed_total - max(0, count - lead) > 0
        last = _base(y + max(0, count - 1) * ROW_PITCH, ROW) if count else y
        bottom = _base(y + count * ROW_PITCH + MORE_NUDGE, SMALL) if left_out else last
        if bottom <= BOTTOM:
            return count
    return 0


def _row(title: str, when: str, y: float, measure: Measure) -> list[Text]:
    base = _base(y, ROW)
    room = RIGHT - MARGIN - measure(when, SMALL, SEMIBOLD) - TIME_GAP
    return [Text(MARGIN, base, ROW, SEMIBOLD, TEXT, ellipsize(title, ROW, SEMIBOLD, room, measure)),
            Text(RIGHT, base, SMALL, SEMIBOLD, TEXT2, when, "right")]


def _all_day_text(names: tuple[str, ...], room: float, measure: Measure) -> str:
    joined = ", ".join(names)
    if len(names) == 1 or measure(joined, ROW, SEMIBOLD) <= room:
        return joined
    return f"{names[0]} and {len(names) - 1} more"


def _centred(ops: list[Text]) -> tuple[Text, ...]:
    """The block moved down into the body area, sitting slightly above its middle."""
    top = min(o.base - o.size * CAP for o in ops)
    bottom = max(o.base for o in ops)
    dy = max(0.0, (BOTTOM - TOP - (bottom - top)) * OPTICAL_CENTRE)
    return tuple(replace(o, base=o.base + dy) for o in ops)
