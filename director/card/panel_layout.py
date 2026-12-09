"""The live-video panel's layout (2B): a rounded frosted panel inset at the bottom of the frame.

Pure: `PanelContent` in, the panel's height and a flat tuple of draw ops (in the 1088 px frame) out.
Rows, each dropped when it has nothing to say, so the panel shrinks from the top:
  1. the title (white) and "· first detail" (grey), the percent in gold on the right;
  2. the hero end time;
  3. the bar;
  4. the other details (grey) on the left, the remaining time (white) on the right.
There is no icon: a progress card has none, so the title starts at the panel's padding.

Every crop ffmpeg makes from these numbers is on even pixels, so 4:2:0 chroma lines up.
"""

from __future__ import annotations

from dataclasses import dataclass

from director.card.delivery_layout import BOLD, FRAME, SEMIBOLD, SEP, STAGE
from director.card.layout import GOLD, TEXT, TEXT2, Measure, Op, Rect, Text, ellipsize
from director.card.np_layout import TRACK_ALPHA, WHITE
from director.card.progress_state import PanelContent

PANEL_INSET = 40
PAD = 44
PANEL_R = 48
ROW1_H = 64  # the header row: as tall as the mock's icon, so the rows below keep their places
SMALL = 40
HERO_SIZE = 104
ROW_GAP = 24
HERO_TO_BAR = 36
BAR_H = STAGE.h
CAP = 0.73  # the face's cap height as a share of its size
MID = 0.36  # a baseline this share of the size below a row's middle centres its text
TEXT_GAP = 24  # least space between a row's left and right texts
PANEL_TINT = 0.85  # bg over the frost; at 0.80 grey text over a white video is 4.14:1 (spec amendment)
HAIRLINE_ALPHA = 0.14
FROST_SIGMA = 28


def _even_up(v: float) -> int:
    n = int(-(-v // 1))
    return n + n % 2


PANEL_MAX_H = _even_up(PAD + ROW1_H + ROW_GAP + round(HERO_SIZE * CAP) + HERO_TO_BAR + BAR_H
                       + ROW_GAP + round(SMALL * CAP) + PAD)
PX = PANEL_INSET
PW = FRAME - 2 * PANEL_INSET
PH = PANEL_MAX_H  # the frosted box ffmpeg blurs: the tallest panel; a shorter one is clipped by its mask
PY = FRAME - PANEL_INSET - PANEL_MAX_H
LEFT = PX + PAD
RIGHT = PX + PW - PAD
WIDTH = RIGHT - LEFT


@dataclass(frozen=True)
class _Row:
    gap: float  # space above, from the row before's bottom (its baseline for text)
    height: float  # from the row's top to its bottom (or baseline)


def layout_panel(c: PanelContent, measure: Measure) -> tuple[int, tuple[Op, ...]]:
    """(the panel's height, its ops). The panel is bottom-anchored at PANEL_INSET above the frame's edge."""
    has_bar, has_bottom = c.fraction is not None, bool(c.details[1:]) or c.remaining is not None
    hero_row = _Row(ROW_GAP, round(HERO_SIZE * CAP)) if c.hero is not None else None
    bar_row = _Row(HERO_TO_BAR if hero_row else ROW_GAP, BAR_H) if has_bar else None
    bottom_row = _Row(ROW_GAP, round(SMALL * CAP)) if has_bottom else None
    rows = [r for r in (hero_row, bar_row, bottom_row) if r is not None]
    h = _even_up(PAD + ROW1_H + sum(r.gap + r.height for r in rows) + PAD)
    y = FRAME - PANEL_INSET - h + PAD
    ops: list[Op] = [*_header(c, y, measure)]
    y += ROW1_H
    if hero_row:
        y += hero_row.gap + hero_row.height
        ops.append(Text(LEFT, y, HERO_SIZE, BOLD, TEXT, ellipsize(c.hero, HERO_SIZE, BOLD, WIDTH, measure)))
    if bar_row:
        y += bar_row.gap
        ops += _bar(c.fraction, y)
        y += bar_row.height
    if bottom_row:
        y += bottom_row.gap + bottom_row.height
        ops += _two_ends(SEP.join(c.details[1:]) if c.details[1:] else None, TEXT2, c.remaining, TEXT, y, measure)
    return h, tuple(ops)


def _header(c: PanelContent, top: float, measure: Measure) -> list[Op]:
    """Title in white, "· first detail" in grey after it, the percent in gold at the right."""
    base = top + ROW1_H / 2 + SMALL * MID
    ops: list[Op] = []
    room = WIDTH
    if c.percent is not None:
        ops.append(Text(RIGHT, base, SMALL, SEMIBOLD, GOLD, c.percent, "right"))
        room -= measure(c.percent, SMALL, SEMIBOLD) + TEXT_GAP
    title = ellipsize(c.title, SMALL, SEMIBOLD, room, measure)
    ops.append(Text(LEFT, base, SMALL, SEMIBOLD, TEXT, title))
    used = measure(title, SMALL, SEMIBOLD)
    if c.details and title == c.title:
        rest = _fit(f"{SEP}{c.details[0]}", room - used, measure)
        if rest is not None:
            ops.append(Text(LEFT + used, base, SMALL, SEMIBOLD, TEXT2, rest))
    return ops


def _fit(s: str, room: float, measure: Measure) -> str | None:
    """`s` ellipsized to `room` at the small size, or None if not even its first letter and '…' fit."""
    cut = ellipsize(s, SMALL, SEMIBOLD, room, measure)
    return cut if measure(cut, SMALL, SEMIBOLD) <= room else None


def _bar(fraction: float, y: float) -> list[Op]:
    ops: list[Op] = [Rect(LEFT, y, WIDTH, BAR_H, BAR_H / 2, WHITE, TRACK_ALPHA)]
    if fraction > 0:  # never narrower than the bar is tall, so the rounded end stays round
        ops.append(Rect(LEFT, y, max(BAR_H, WIDTH * min(1.0, fraction)), BAR_H, BAR_H / 2, GOLD))
    return ops


def _two_ends(left: str | None, left_color: str, right: str | None, right_color: str, base: float,
              measure: Measure) -> list[Op]:
    """A row with text at both ends: the right one whole (ellipsized only alone), the left cut to fit."""
    ops: list[Op] = []
    room = WIDTH
    if right is not None:
        right = ellipsize(right, SMALL, SEMIBOLD, WIDTH, measure)
        ops.append(Text(RIGHT, base, SMALL, SEMIBOLD, right_color, right, "right"))
        room -= measure(right, SMALL, SEMIBOLD) + TEXT_GAP
    cut = None if left is None else _fit(left, room, measure)
    if cut is not None:
        ops.append(Text(LEFT, base, SMALL, SEMIBOLD, left_color, cut))
    return ops
