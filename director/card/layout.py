"""The card layout: started as a port of the original design mockup, now the
"Text first" layout: a lead line, then the highlight, then field rows.

`decide` turns a card, its formatted values and the live facts (HA link, coordinates,
usable tiles, a fetched image) into `CardContent`. `layout_card` turns that into a flat
tuple of draw ops in design units (a 2160 square); the renderer scales every number by
output / 2160 and rounds once, at paint time.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Literal, NamedTuple

from director.card import DESIGN_SIZE
from director.card.header.tokens import BODY_TOP, FRAME
from director.rules import Card

DESIGN = DESIGN_SIZE
LINE = 1.2  # a text line of size s takes s × LINE ...
BASE = 0.96  # ... and its baseline sits s × BASE below the line's top

BG = "#0b0b0d"
TILE = "#1c1c1f"
TEXT = "#f3f3f3"
TEXT2 = "#9e9ea6"
TEXT3 = "#6e6e76"
GOLD = "#ffb547"

LABEL, VALUE, TITLE, BIG = 500, 600, 700, 700  # weights
WAITING_TEXT = "Waiting for Home Assistant"
ELLIPSIS = "…"

Measure = Callable[[str, float, int], float]  # (text, size, weight) -> advance width, design units
Variant = Literal["map", "no_map", "waiting"]


@dataclass(frozen=True)
class Slot:
    """The highlight tile. `w`/`h` of 0 mean "fill that side"."""
    w: float
    h: float
    gap: float
    r: float
    pad: float
    label: float
    value: tuple[float, ...]


@dataclass(frozen=True)
class Header:
    image: float
    image_gap: float
    title: tuple[float, ...]
    title2: tuple[float, ...]
    gap: float  # header bottom to the next block


@dataclass(frozen=True)
class Lead:
    """The lead line: one field, full width, the largest text on the card."""
    label: float
    label_gap: float
    value: tuple[float, ...]
    gap: float  # lead bottom to the field rows


@dataclass(frozen=True)
class Flow:
    """Field rows: label over value, packed left to right in configured order."""
    steps: tuple[tuple[float, float], ...]  # (value, label), largest first
    col_gap: float
    label_gap: float  # × value size
    row_gap: float  # × value size
    long_share: float  # a value wider than a row may ellipsize to share one, keeping this share of it


@dataclass(frozen=True)
class Params:
    margin: float
    header: Header
    lead: Lead
    flow: Flow
    slot: Slot


# Text first (delivery legibility pass): the lead line is the most legible thing, then the
# highlight value, then field values; the title sits below the values.
MAP = Params(
    margin=72,
    header=Header(image=112, image_gap=32, title=(88, 80, 72, 64), title2=(), gap=40),
    lead=Lead(label=48, label_gap=16, value=(216, 208, 200, 192, 184, 176, 168, 160, 152), gap=40),
    flow=Flow(steps=((144, 48), (128, 46), (112, 44), (96, 40), (84, 38), (72, 36)),
              col_gap=80, label_gap=0.12, row_gap=0.4, long_share=0.5),
    slot=Slot(w=560, h=0, gap=48, r=48, pad=56, label=48, value=(192, 176, 160, 144, 128, 112, 96)))
MAP_H, MAP_R, PANEL_GAP = 864, 56, 56
MAP_SHRINK = 200  # the map gives up this much of MAP_H to the shared header; its text stack gives up the rest
FULL = Params(
    margin=120,
    header=Header(image=160, image_gap=40, title=(112, 96, 88, 80), title2=(88, 72), gap=64),
    lead=Lead(label=56, label_gap=20, value=(240, 224, 216, 208, 200, 192, 184, 176, 168), gap=64),
    flow=Flow(steps=((192, 60), (176, 58), (168, 56), (152, 52), (144, 48), (128, 46), (112, 44), (96, 40), (84, 38), (72, 36)),
              col_gap=96, label_gap=0.12, row_gap=0.4, long_share=0.5),
    slot=Slot(w=0, h=440, gap=80, r=56, pad=72, label=56, value=(200, 184, 168, 152, 136, 120)))
WAIT_HEADER = Header(image=200, image_gap=40, title=(120, 104, 88, 72), title2=(88, 72), gap=96)
WAIT_SIZE, DOT, DOT_GAP = 80, 24, 24
CAP = 0.73  # a face's cap height as a share of its size
# The shared header (director.card.header) owns the top of the frame: the card's first ink starts at BODY_TOP.
BODY_TOP_D = BODY_TOP * DESIGN / FRAME


class Box(NamedTuple):
    x: float
    y: float
    w: float
    h: float


class FieldView(NamedTuple):
    label: str
    value: str | None  # formatted; None = hidden


@dataclass(frozen=True)
class CardContent:
    title: str
    fields: tuple[FieldView, ...]
    highlight: int | None
    image: bool
    map: bool
    waiting: bool
    lead: int | None = None  # the field shown as the lead line

    @property
    def variant(self) -> Variant:
        return "waiting" if self.waiting else "map" if self.map else "no_map"


# ---- draw ops ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Text:
    x: float
    base: float
    size: float
    weight: int
    color: str
    s: str
    align: Literal["left", "center", "right"] = "left"


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float
    r: float
    fill: str
    alpha: float = 1.0  # the fill's opacity over what is under it


@dataclass(frozen=True)
class Picture:
    kind: Literal["map", "image"]
    x: float
    y: float
    w: float
    h: float
    r: float


@dataclass(frozen=True)
class Dot:
    x: float
    y: float
    d: float
    fill: str


Op = Text | Rect | Picture | Dot


def js_round(value: float) -> int:
    """Math.round: halves go up (Python's round() goes to even)."""
    return math.floor(value + 0.5)


# ---- the decision ------------------------------------------------------------------------------

def visible(value: str | None) -> bool:
    return value is not None and value != ""


def decide(card: Card, values: Sequence[str | None], *, has_coords: bool, map_usable: bool,
           has_image: bool, ha_connected: bool, timed: Sequence[bool] = ()) -> CardContent:
    """`values[i]` is field i's formatted value (None = hidden);
    `timed[i]` says it shows a moment. The first visible timed field that isn't the highlight leads."""
    fields = tuple(FieldView(f.label, v) for f, v in zip(card.fields, values, strict=True))
    hi = card.highlight_field
    highlight = hi if hi is not None and visible(fields[hi].value) else None
    lead = next((i for i, (f, t) in enumerate(zip(fields, timed)) if t and visible(f.value) and i != highlight),
                None)
    return CardContent(
        title=card.title,
        fields=fields,
        highlight=highlight,
        image=card.image_entity is not None and has_image,
        map=card.map is not None and has_coords and map_usable,
        waiting=not ha_connected,
        lead=lead,
    )


# ---- layout ------------------------------------------------------------------------------------

def layout_card(card: CardContent, measure: Measure) -> tuple[Op, ...]:
    if card.waiting:
        return _waiting_layout(card, measure)
    hi = card.fields[card.highlight] if card.highlight is not None else None
    lead = card.fields[card.lead] if card.lead is not None and card.lead != card.highlight else None
    lead = lead if lead is not None and visible(lead.value) else None
    rest = [f for i, f in enumerate(card.fields)
            if visible(f.value) and i != card.highlight and (lead is None or i != card.lead)]
    return (_map_layout if card.map else _full_layout)(card, hi, lead, rest, measure)


def _map_layout(card: CardContent, hi: FieldView | None, lead: FieldView | None, rest: list[FieldView],
                measure: Measure) -> tuple[Op, ...]:
    """The map under the shared header (about 40 %), the highlight tile beside it, the text stack below."""
    p, m = MAP, MAP.margin
    inner = DESIGN - 2 * m
    map_w = inner - p.slot.w - p.slot.gap if hi is not None else inner
    ranks = _rank(hi, lead, inner, p.slot.w, p, measure)
    map_h = MAP_H - MAP_SHRINK  # starts under the shared header; the stack below it gives up the rest of the band
    ops: list[Op] = [Picture("map", m, BODY_TOP_D, map_w, map_h, MAP_R)]
    if hi is not None:
        ops += _highlight(Box(m + map_w + p.slot.gap, BODY_TOP_D, p.slot.w, map_h), hi, p.slot, ranks.highlight,
                          measure)
    top = BODY_TOP_D + map_h + PANEL_GAP
    ops += _stack(Box(m, top, inner, DESIGN - m - top), card, lead, rest, p, ranks, measure, max_lines=1)
    return tuple(ops)


def _full_layout(card: CardContent, hi: FieldView | None, lead: FieldView | None, rest: list[FieldView],
                 measure: Measure) -> tuple[Op, ...]:
    """The same stack scaled up to the whole frame, the highlight tile across the bottom."""
    p, m = FULL, FULL.margin
    area = Box(m, BODY_TOP_D, DESIGN - 2 * m, DESIGN - m - BODY_TOP_D)
    ranks = _rank(hi, lead, area.w, area.w, p, measure)
    ops: list[Op] = []
    if hi is not None:
        slot = Box(area.x, area.y + area.h - p.slot.h, area.w, p.slot.h)
        ops += _highlight(slot, hi, p.slot, ranks.highlight, measure)
        area = area._replace(h=slot.y - p.slot.gap - area.y)
    return (*_stack(area, card, lead, rest, p, ranks, measure, max_lines=2), *ops)


FIELD_TO_LEAD = 0.8  # field values stay at most this × the lead, so the lead stays clearly dominant


class Ranks(NamedTuple):
    """Text first: the lead line outranks the highlight value, which outranks every field value."""
    lead: float | None
    highlight: float | None  # None: no tile

    def field_fits(self, v: float) -> bool:
        return ((self.lead is None or v <= self.lead * FIELD_TO_LEAD)
                and (self.highlight is None or v < self.highlight))


def _rank(hi: FieldView | None, lead: FieldView | None, lead_w: float, slot_w: float, p: Params,
          measure: Measure) -> Ranks:
    lead_size = None if lead is None else _first_fit(lead.value or "", p.lead.value, VALUE, lead_w, measure)
    ladder = tuple(v for v in p.slot.value if lead_size is None or v < lead_size) or p.slot.value[-1:]
    hi_size = ladder[-1] if hi is None else _first_fit(hi.value or "", ladder, BIG, slot_w - 2 * p.slot.pad, measure)
    return Ranks(lead_size, hi_size if hi is not None else None)


def _first_fit(s: str, ladder: Sequence[float], weight: int, w: float, measure: Measure) -> float:
    """The first ladder size at which `s` fits `w`, else the last (where it ellipsizes)."""
    return next((v for v in ladder if measure(s, v, weight) <= w), ladder[-1])


def _stack(box: Box, card: CardContent, lead: FieldView | None, rest: list[FieldView], p: Params, ranks: Ranks,
           measure: Measure, max_lines: int) -> list[Op]:
    """Header, then the lead line, then the field rows, top-aligned in `box`."""
    ops, head_h = _header(box, card.title, card.image, p.header, measure, max_lines)
    y = box.y + head_h + p.header.gap
    if lead is not None and ranks.lead is not None:
        lead_ops, lead_h = _lead(Box(box.x, y, box.w, 0), lead, ranks.lead, p.lead, measure)
        ops += lead_ops
        y += lead_h + p.lead.gap
    steps = tuple(st for st in p.flow.steps if ranks.field_fits(st[0])) or p.flow.steps[-1:]
    flow = p.flow if steps == p.flow.steps else replace(p.flow, steps=steps)
    ops += _flow(Box(box.x, y, box.w, box.y + box.h - y), rest, flow, measure)
    return ops


def _waiting_layout(card: CardContent, measure: Measure) -> tuple[Op, ...]:
    p, m = FULL, FULL.margin
    area = Box(m, BODY_TOP_D, DESIGN - 2 * m, DESIGN - m - BODY_TOP_D)
    head_ops, head_h = _header(area, card.title, False, WAIT_HEADER, measure, max_lines=2)  # no HA image
    mid = area.y + head_h + (area.h - head_h) / 2  # centre of the space under the title
    # Three static dots, not a spinner: the frame can sit unchanged for 30 s.
    dots = tuple(Dot(DESIGN / 2 + i * (DOT + DOT_GAP) - DOT / 2, mid - 64 - DOT, DOT, TEXT3) for i in (-1, 0, 1))
    line = Text(DESIGN / 2, mid + 16 + WAIT_SIZE * BASE, WAIT_SIZE, VALUE, TEXT2, WAITING_TEXT, "center")
    return (*head_ops, *dots, line)


def _header(box: Box, title: str, image: bool, p: Header, measure: Measure,
            max_lines: int) -> tuple[list[Op], float]:
    """Title row: an optional image (centre-cropped square, radius 25 %) and the title. The row's first ink sits at
    `box.y`: the image's top, or without an image the title's cap line."""
    ops: list[Op] = []
    x, w, img_h = box.x, box.w, 0.0
    if image:
        ops.append(Picture("image", x, box.y, p.image, p.image, js_round(p.image * 0.25)))
        x += p.image + p.image_gap
        w -= p.image + p.image_gap
        img_h = p.image
    size, lines = _fit_title(title, w, p, measure, max_lines)
    line_h = size * LINE
    text_h = line_h * len(lines)
    lift = 0.0 if image else size * (BASE - CAP)  # the space above the first cap line
    h = max(img_h, text_h - lift)
    y0 = box.y + (h - text_h) / 2 if image else box.y - lift
    ops += [Text(x, y0 + i * line_h + size * BASE, size, TITLE, TEXT, s) for i, s in enumerate(lines)]
    return ops, h


def _fit_title(title: str, w: float, p: Header, measure: Measure, max_lines: int) -> tuple[float, list[str]]:
    for size in p.title:
        if measure(title, size, TITLE) <= w:
            return size, [title]
    if max_lines > 1:
        for size in p.title2:
            a, b = _wrap2(title, size, w, measure)
            if measure(b, size, TITLE) <= w:
                return size, [a, b]
        size = p.title2[-1]
        a, b = _wrap2(title, size, w, measure)
        return size, [a, ellipsize(b, size, TITLE, w, measure)]
    size = p.title[-1]
    return size, [ellipsize(title, size, TITLE, w, measure)]


def _wrap2(s: str, size: float, w: float, measure: Measure) -> tuple[str, str]:
    """Greedy: as many words as fit on line one, the rest on line two."""
    words = s.split(" ")
    i = 1
    while i < len(words) and measure(" ".join(words[:i + 1]), size, TITLE) <= w:
        i += 1
    return " ".join(words[:i]), " ".join(words[i:])


def _lead(box: Box, f: FieldView, size: float, p: Lead, measure: Measure) -> tuple[list[Op], float]:
    """Label over the value, full width; a value too wide at `size` (the ladder's last) ellipsizes."""
    value_top = box.y + p.label * LINE + p.label_gap
    return [
        Text(box.x, box.y + p.label * BASE, p.label, LABEL, TEXT2, ellipsize(f.label, p.label, LABEL, box.w, measure)),
        Text(box.x, value_top + size * BASE, size, VALUE, TEXT, ellipsize(f.value or "", size, VALUE, box.w, measure)),
    ], p.label * LINE + p.label_gap + size * LINE


class Placed(NamedTuple):
    field: FieldView
    w: float  # the width it takes in its row; a value wider than this ellipsizes


def _row_h(v: float, label: float, p: Flow) -> float:
    return label * LINE + js_round(v * p.label_gap) + v * LINE


def _flow(box: Box, fields: list[FieldView], p: Flow, measure: Measure) -> list[Op]:
    """Field rows: label over value, packed in order at the step `choose_flow` picks."""
    if not fields:
        return []
    v, label, rows = choose_flow(box, fields, p, measure)
    row_h, row_gap = _row_h(v, label, p), js_round(v * p.row_gap)
    ops: list[Op] = []
    for r, row in enumerate(rows):
        y = box.y + r * (row_h + row_gap)
        x = box.x
        for placed in row:
            f = placed.field
            ops.append(Text(x, y + label * BASE, label, LABEL, TEXT2,
                            ellipsize(f.label, label, LABEL, placed.w, measure)))
            ops.append(Text(x, y + label * LINE + js_round(v * p.label_gap) + v * BASE, v, VALUE, TEXT,
                            ellipsize(f.value or "", v, VALUE, placed.w, measure)))
            x += placed.w + p.col_gap
    return ops


def choose_flow(box: Box, fields: Sequence[FieldView], p: Flow,
                measure: Measure) -> tuple[float, float, list[list[Placed]]]:
    """(value size, label size, rows): the largest step whose rows fit the height. At each step, a row
    per field first; then fields sharing rows; then a value too long for any row giving up width to
    share one."""
    def height(rows: list[list[Placed]], v: float, label: float) -> float:
        return len(rows) * _row_h(v, label, p) + (len(rows) - 1) * js_round(v * p.row_gap)

    for v, label in p.steps:
        for mode in PACK_MODES:
            rows = pack(fields, v, label, box.w, p, measure, mode=mode)
            if height(rows, v, label) <= box.h:
                return v, label, rows
    v, label = p.steps[-1]  # nothing fits: the floor step; the frame clips any overflow
    return v, label, pack(fields, v, label, box.w, p, measure, mode="elastic")


PackMode = Literal["column", "rows", "elastic"]
PACK_MODES: tuple[PackMode, ...] = ("column", "rows", "elastic")


def pack(fields: Sequence[FieldView], v: float, label: float, w: float, p: Flow, measure: Measure, *,
         mode: PackMode) -> list[list[Placed]]:
    """Rows in configured order, every value at the step size: one field per row ("column"), or greedy
    rows. A value wider than a whole row ellipsizes: on a row of its own, or ("elastic") sharing one
    while it keeps at least `long_share` of it."""
    def natural(f: FieldView) -> float:
        return max(measure(f.value or "", v, VALUE), measure(f.label, label, LABEL))

    def need(n: float) -> float:
        return min(n, w * p.long_share) if mode == "elastic" and n > w else min(n, w)

    rows: list[list[FieldView]] = []
    used = -p.col_gap
    for f in fields:
        n = need(natural(f))
        if rows and mode != "column" and used + p.col_gap + n <= w:
            rows[-1].append(f)
            used += p.col_gap + n
        else:
            rows.append([f])
            used = n
    return [_widths(row, [natural(f) for f in row], w, p.col_gap) for row in rows]


def _widths(row: list[FieldView], naturals: list[float], w: float, col_gap: float) -> list[Placed]:
    """Natural widths; a too-long value (at most one per row, as each keeps half of it) takes what is left."""
    room = w - col_gap * (len(row) - 1)
    if sum(naturals) <= room:
        return [Placed(f, n) for f, n in zip(row, naturals)]
    longest = max(range(len(row)), key=lambda i: naturals[i])
    rest = sum(n for i, n in enumerate(naturals) if i != longest)
    return [Placed(f, room - rest if i == longest else n) for i, (f, n) in enumerate(zip(row, naturals))]


def _highlight(slot: Box, f: FieldView, s: Slot, size: float, measure: Measure) -> list[Op]:
    """Highlight tile: label at the top left, the value large at the bottom left."""
    w = slot.w - 2 * s.pad
    value = f.value or ""
    return [
        Rect(slot.x, slot.y, slot.w, slot.h, s.r, TILE),
        Text(slot.x + s.pad, slot.y + s.pad + s.label * BASE, s.label, LABEL, TEXT2,
             ellipsize(f.label, s.label, LABEL, w, measure)),
        Text(slot.x + s.pad, slot.y + slot.h - s.pad, size, BIG, TEXT, ellipsize(value, size, BIG, w, measure)),
    ]


def ellipsize(s: str, size: float, weight: int, w: float, measure: Measure) -> str:
    """Trim characters, strip the trailing space, add '…', until it fits."""
    if measure(s, size, weight) <= w:
        return s
    n = len(s)
    while n > 1 and measure(s[:n].rstrip() + ELLIPSIS, size, weight) > w:
        n -= 1
    return s[:n].rstrip() + ELLIPSIS


def wrap_lines(s: str, size: float, weight: int, w: float, measure: Measure, max_lines: int) -> list[str]:
    """Greedy word wrap into at most `max_lines` lines inside `w`; what doesn't fit ends the last line with '…'."""
    words = s.split()
    lines: list[str] = []
    i = 0
    while i < len(words) and len(lines) < max_lines - 1:
        j = i + 1
        while j < len(words) and measure(" ".join(words[i:j + 1]), size, weight) <= w:
            j += 1
        lines.append(" ".join(words[i:j]))
        i = j
    if i < len(words):
        lines.append(" ".join(words[i:]))
    return [ellipsize(line, size, weight, w, measure) for line in lines] or [""]
