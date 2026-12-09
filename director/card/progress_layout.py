"""The progress card's layout (option A), in the 1088 px frame.

Pure: `ProgressContent` (already formatted strings) in, a flat tuple of draw ops out. Same
conventions as the delivery layout: the renderer scales every number by size / 1088 and
rounds once. The glow is the renderer's; this module draws the clock, the title (alone, from the left
margin: there is no icon), the hero and detail lines, the bar and its times.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, tzinfo

from director.card.delivery_layout import BOLD, CLOCK, FRAME, MARGIN, SEMIBOLD, SEP, STAGE
from director.card.format import clock_time
from director.card.layout import BG, GOLD, TEXT, TEXT2, Measure, Op, Rect, Text, ellipsize
from director.card.np_layout import BAR_Y, TIMES, TRACK_ALPHA, WHITE
from director.card.progress_state import ProgressContent

CENTRE = FRAME / 2
RIGHT = FRAME - MARGIN
WIDTH = FRAME - 2 * MARGIN

HERO_LADDER = (136, 120, 104, 92, 80)  # the first size at which the hero fits on one line
HERO_BASE = 760  # fixed: a shrunk hero never moves the header above it
CAP = 0.73  # the face's cap height as a share of its size
HERO_TO_DETAIL = 40
DETAIL_SIZE = 56
DETAIL_BASE = HERO_BASE + HERO_TO_DETAIL + round(DETAIL_SIZE * CAP)
HEADER_H = 136  # the header row: the title alone, in a row as tall as the hero's ladder allows
HEADER_TOP = HERO_BASE - round(HERO_LADDER[0] * CAP) - HERO_TO_DETAIL - HEADER_H  # sized for the largest hero
TITLE_BASE = HEADER_TOP + HEADER_H / 2 + DETAIL_SIZE * 0.36  # the title's middle on the row's


CHIP_Y = 380  # clear of the header row below it (HEADER_TOP)
CHIP_H = 48
CHIP_SIZE = 26
CHIP_PAD = 18
CHIP_ALPHA = 0.62


def layout_progress(c: ProgressContent, measure: Measure) -> tuple[Op, ...]:
    ops: list[Op] = [Text(CENTRE, CLOCK.base, CLOCK.size, CLOCK.weight, TEXT, c.clock, "center"), _title(c, measure),
                     _hero(c.hero, measure), *_details(c.details, measure), *_bar(c, measure)]
    return tuple(ops)


def _title(c: ProgressContent, measure: Measure) -> Text:
    return Text(MARGIN, TITLE_BASE, DETAIL_SIZE, SEMIBOLD, TEXT2, ellipsize(c.title, DETAIL_SIZE, SEMIBOLD, WIDTH, measure))


def _hero(hero: str, measure: Measure) -> Text:
    size = next((s for s in HERO_LADDER if measure(hero, s, BOLD) <= WIDTH), HERO_LADDER[-1])
    return Text(MARGIN, HERO_BASE, size, BOLD, TEXT, ellipsize(hero, size, BOLD, WIDTH, measure))


def _details(details: Sequence[str], measure: Measure) -> list[Op]:
    """The first value in white, the rest as one grey run after it; one line, cut at the margin.
    A first value that overflows alone is ellipsized and the rest dropped."""
    if not details:
        return []
    first = ellipsize(details[0], DETAIL_SIZE, SEMIBOLD, WIDTH, measure)
    ops: list[Op] = [Text(MARGIN, DETAIL_BASE, DETAIL_SIZE, SEMIBOLD, TEXT, first)]
    rest = "".join(f"{SEP}{d}" for d in details[1:])
    used = measure(first, DETAIL_SIZE, SEMIBOLD)
    if rest and first == details[0]:
        ops.append(Text(MARGIN + used, DETAIL_BASE, DETAIL_SIZE, SEMIBOLD, TEXT2,
                        ellipsize(rest, DETAIL_SIZE, SEMIBOLD, WIDTH - used, measure)))
    return ops


def _bar(c: ProgressContent, measure: Measure) -> list[Op]:
    size, weight, base = TIMES
    ops: list[Op] = []
    if c.fraction is not None:
        ops.append(Rect(STAGE.x, BAR_Y, STAGE.w, STAGE.h, STAGE.h / 2, WHITE, TRACK_ALPHA))
        if c.fraction > 0:  # never narrower than the bar is tall, so the rounded end stays round
            ops.append(Rect(STAGE.x, BAR_Y, max(STAGE.h, STAGE.w * c.fraction), STAGE.h, STAGE.h / 2, GOLD))
        if c.elapsed:
            ops.append(Text(MARGIN, base, size, weight, TEXT, c.elapsed))
    ops.append(Text(RIGHT, base, size, weight, TEXT2, c.remaining, "right"))
    return ops


def snapshot_chip(at: datetime, tz: tzinfo, measure: Measure) -> tuple[Op, ...]:
    """A translucent chip on the right margin: "Snapshot 7:29 PM", the local time of the camera still."""
    text = f"Snapshot {clock_time(at, tz)}"
    w = measure(text, CHIP_SIZE, SEMIBOLD) + 2 * CHIP_PAD
    x = RIGHT - w
    return (Rect(x, CHIP_Y, w, CHIP_H, CHIP_H / 2, BG, CHIP_ALPHA),
            Text(x + CHIP_PAD, CHIP_Y + CHIP_H / 2 + CHIP_SIZE * 0.36, CHIP_SIZE, SEMIBOLD, TEXT, text))
