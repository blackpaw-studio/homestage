"""Shared header + live activities: design mockups. Not production code.

Renders each source with the project's real renderers and fixture scenes (tests/np_scenes.py,
tests/card_scenes.py), with the source's own clock suppressed, then paints the proposed shared
header over it. Directions: A, B, C, B+ (here) and ios (ios.py, the current proposal). Activity data
is fixture data; nothing calls HA.

    uv run --frozen python docs/design/live-activity/mock.py OUT_DIR [DIRECTION ...]   # default: Bplus ios

writes <dir>-<shot>.png for each direction and shot, contact-<dir>.png per direction, crops-ios.png (the
ios header at 1:1) and compare.png (the same activity shots across the directions) into OUT_DIR. Only
compare.png, contact-ios.png and crops-ios.png are committed (shots/).
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import ios  # noqa: E402
import padding  # noqa: E402
from activities import (  # noqa: E402
    CHART_MAX_MM, HEAVY_MM, LIGHT_MM, NOTE_FIX, RAIN_FIX, SCORE_FIX, Activity, Note, RainNextHour, Scoreboard,
    rain_headline,
)
from prims import (  # noqa: E402
    BOLD, FRAME, MARGIN, MEDIUM, SEMIBOLD, D, P, Prim, R, T, cap, ellipsize, halo, measure, over, paint,
)

from director.card import delivery_render, np_layout, np_render, panel_render, progress_render, render  # noqa: E402
from director.card.delivery_layout import CLOCK  # noqa: E402
from director.card.fonts import load_font  # noqa: E402
from director.card.format import wall_clock  # noqa: E402
from director.card.layout import BG, GOLD, TEXT, TEXT2, Text  # noqa: E402
from director.card.np_layout import Halo  # noqa: E402
from director.card.panel_layout import FROST_SIGMA, HAIRLINE_ALPHA  # noqa: E402
from director.card.render import _rgb, _square, rounded_mask  # noqa: E402

RED = "#ff453a"
RAIN = ("#a6d8ff", "#55a8ff", "#3b6cf5")  # light, moderate, heavy
SECONDARY = 0.86  # the secondary run's size, as a share of the primary


# ---- the header directions -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Direction:
    key: str
    name: str
    blurb: str
    clock: tuple[int, int]  # px, baseline (weight is CLOCK's 600); cap top stays at ~60 in every direction
    band: tuple[int, int]  # the activity's box, top and height: centred on the clock's cap
    gap: int  # clock (widest for its hour digits) to activity
    px: int  # the activity's primary type size; secondary runs at SECONDARY of it
    style: Literal["flush", "pill", "island"]
    divider: bool = False
    pill_pad: int = 0  # the capsule's padding beyond the band, all round (horizontal gets +8)
    pill_tint: float = 0.0
    score_row: bool = False  # the scoreboard on one row (B+) rather than the two-row stack
    art_drop: int = 0  # NP's square art moves down this far to clear the capsule


DIRECTIONS = (
    Direction("A", "Compact", "84 px clock (today's NP / delivery size) · flush text on the halo · hairline divider",
              (84, 121), (40, 104), 28, 44, "flush", divider=True),
    Direction("B", "Glass", "110 px clock · activity in a frosted capsule that hugs its content",
              (110, 140), (54, 92), 28, 40, "pill", pill_pad=14, pill_tint=0.62),
    Direction("Bplus", "Glass, large type", "B+ · 110 px clock · frosted capsule grown to C's 52 px activity type",
              (110, 140), (42, 116), 28, 52, "pill", pill_pad=14, pill_tint=0.62, score_row=True,
              art_drop=8),
    Direction("C", "Bold", "136 px clock (the info card's size) · flush, no divider, larger activity type",
              (136, 159), (44, 132), 44, 52, "flush"),
    Direction("ios", "iOS", "Lock Screen clock · a Dynamic Island beside it: black capsule, concentric margins, "
              "SF-style symbols, tabular figures", (ios.CLOCK_PX, ios.CLOCK_BASE), (ios.TOP, ios.H), ios.GAP,
              ios.TITLE, "island", art_drop=ios.HEADER_BOTTOM - np_layout.ART.top),
)


def header_bottom(d: Direction) -> int:
    if d.style == "island":
        return ios.HEADER_BOTTOM
    top, h = d.band
    return top + h + d.pill_pad + 16


def frost(base: Image.Image, box: tuple[int, int, int, int], tint: float) -> Image.Image:
    """A capsule of blurred backdrop, tinted toward bg, with the stream panel's 2 px hairline."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    pad = FROST_SIGMA * 2
    region = base.crop((x0 - pad, y0 - pad, x1 + pad, y1 + pad)).filter(ImageFilter.GaussianBlur(FROST_SIGMA))
    glass = region.crop((pad, pad, pad + w, pad + h))
    glass = Image.blend(glass, Image.new("RGB", (w, h), _rgb(BG)), tint)
    shape = rounded_mask((w, h), h / 2)
    out = base.copy()
    out.paste(glass, (x0, y0), shape)
    inner = Image.new("L", (w, h), 0)
    inner.paste(rounded_mask((w - 4, h - 4), h / 2 - 2), (2, 2))
    ring = ImageChops.subtract(shape, inner).point(lambda v: round(v * HAIRLINE_ALPHA))
    layer = Image.new("L", base.size, 0)
    layer.paste(ring, (x0, y0))
    return over(out, "#ffffff", layer)


# ---- activity templates (A, B, C, B+) ------------------------------------------------------------------

@dataclass(frozen=True)
class Drawn:
    prims: tuple[Prim, ...]
    w: float  # natural width: a pill hugs it


def _rain_colour(v: float) -> str:
    return RAIN[0] if v < LIGHT_MM else RAIN[1] if v < HEAVY_MM else RAIN[2]


def draw_rain(a: RainNextHour, now: datetime, x: float, y: float, w: float, h: float, px: int) -> Drawn:
    base = y + cap(px)
    head, tail = rain_headline(a, now)
    short = head.replace("starting in", "in")
    terse = head.replace("Rain starting in", "In")  # the chart already says rain
    level_only = f"{tail.split(' by ')[0].lstrip(' ·')} rain by {tail.split(' by ')[1]}" if tail else short
    # The first that fits, intensity kept over wording: long + intensity, short + intensity,
    # terse + intensity, "Heavy rain by 9:45", then the long and short heads alone (ellipsized)
    tiers = ((head, tail), (short, tail), (terse, tail), (level_only, ""), (head, ""), (short, ""))
    fits = [(hd, tl) for hd, tl in tiers
            if measure(hd, px, SEMIBOLD) + (measure(tl, px, MEDIUM) if tl else 0) <= w]
    head, tail = fits[0] if fits else (short, "")
    prims: list[Prim] = [T(x, base, px, SEMIBOLD, TEXT, ellipsize(head, px, SEMIBOLD, w))]
    if tail:
        prims.append(T(x + measure(head, px, SEMIBOLD), base, px, MEDIUM, TEXT2, tail))
    top, bottom = base + px * 0.36, y + h
    gap = 2 if w < 900 else 3
    bw = (w - 59 * gap) / 60
    prims.append(R(x, bottom - 2, w, 2, 1, TEXT, 0.22))
    for q in (15, 30, 45):  # quarter-hour ticks on the baseline
        prims.append(R(x + q * (bw + gap) - gap / 2 - 1, bottom - 8, 2, 8, 1, TEXT, 0.35))
    for i, v in enumerate(a.mm):
        if v <= 0:
            continue
        bh = max(4.0, (bottom - top) * math.sqrt(min(v, CHART_MAX_MM) / CHART_MAX_MM))
        prims.append(R(x + i * (bw + gap), bottom - bh, bw, bh, min(bw / 2, 3), _rain_colour(v), z=1))
    return Drawn(tuple(prims), w)


def draw_score(a: Scoreboard, x: float, y: float, w: float, h: float, px: int) -> Drawn:
    row = h * 0.47
    disc = row * 0.92
    abbr_px, score_px = round(px * SECONDARY), round(px * 1.05)
    abbr_x = x + disc + row * 0.32
    abbr_w = max(measure(t[0], abbr_px, BOLD) for t in a.teams)
    score_r = abbr_x + abbr_w + row * 0.6 + max(measure(str(t[3]), score_px, BOLD) for t in a.teams)
    lead = max(t[3] for t in a.teams)
    prims: list[Prim] = []
    for i, (abbr, mono, colour, score) in enumerate(a.teams):
        cy = y + row / 2 + i * (h - row)
        prims += [D(x + disc / 2, cy, disc, colour),
                  T(x + disc / 2, cy, disc * 0.5, BOLD, "#ffffff", mono, "mm", z=2),
                  T(abbr_x, cy + cap(abbr_px) / 2, abbr_px, BOLD, TEXT, abbr),
                  T(score_r, cy + cap(score_px) / 2, score_px, BOLD, TEXT if score == lead else TEXT2, str(score), "rs")]
    sx = score_r + row * 0.9
    dot = row * 0.30
    cy0, cy1 = y + row / 2, y + h - row / 2
    if a.live:
        prims.append(D(sx + dot / 2, cy0, dot, RED))
    px_x = sx + (dot + row * 0.22 if a.live else 0)
    prims += [T(px_x, cy0 + cap(abbr_px) / 2, abbr_px, SEMIBOLD, TEXT, a.period),
              T(px_x, cy1 + cap(abbr_px) / 2, abbr_px, SEMIBOLD, TEXT2, a.clock)]
    right = max(px_x + measure(a.period, abbr_px, SEMIBOLD), px_x + measure(a.clock, abbr_px, SEMIBOLD))
    return Drawn(tuple(prims), right - x)


def _garage(cx: float, cy: float, s: float, colour: str) -> list[Prim]:
    """A garage pictogram: roof, then the door's slats, in bg over the accent disc."""
    hw = s * 0.5
    roof = P(((cx - hw, cy - s * 0.12), (cx, cy - s * 0.5), (cx + hw, cy - s * 0.12)), colour)
    slats = [R(cx - s * 0.36, cy - s * 0.04 + i * s * 0.17, s * 0.72, s * 0.1, s * 0.03, colour, z=2) for i in range(3)]
    return [roof, *slats]


def draw_note(a: Note, x: float, y: float, w: float, h: float, px: int) -> Drawn:
    d = h * 0.86
    cy = y + h / 2
    tx = x + d + h * 0.24
    title_px, detail_px = px, round(px * SECONDARY)
    tw = w - (tx - x)
    title = ellipsize(a.title, title_px, SEMIBOLD, tw)
    detail = ellipsize(a.detail, detail_px, MEDIUM, tw)
    line_gap = (h - cap(title_px) - cap(detail_px)) / 3  # two cap blocks, evenly spaced in the band
    tb = y + line_gap + cap(title_px)
    db = tb + line_gap + cap(detail_px)
    prims: list[Prim] = [D(x + d / 2, cy, d, a.accent), *_garage(x + d / 2, cy + d * 0.04, d * 0.52, BG),
                         T(tx, tb, title_px, SEMIBOLD, TEXT, title), T(tx, db, detail_px, MEDIUM, TEXT2, detail)]
    right = tx + max(measure(title, title_px, SEMIBOLD), measure(detail, detail_px, MEDIUM))
    return Drawn(tuple(prims), right - x)


ROW_DISC, ROW_GAP, ROW_SCORE_GAP, ROW_STATUS_GAP = 44, 12, 18, 24  # one-row scorebug spacing
ROW_INSET = 18  # beyond the capsule's padding: a one-row activity clears the curve with less


def _row_teams(a: Scoreboard, x: float, cy: float, px: int, abbr_px: int) -> tuple[list[Prim], float]:
    """[H] HAR  3 – 2  SUM [S]: the score is the largest element, the teams mirror either side of it."""
    (aw, am, ac, asc), (hw, hm, hc, hsc) = a.teams
    score = f"{asc} – {hsc}"
    tb = cy + cap(abbr_px) / 2
    prims: list[Prim] = [D(x + ROW_DISC / 2, cy, ROW_DISC, ac),
                         T(x + ROW_DISC / 2, cy, ROW_DISC * 0.5, BOLD, "#ffffff", am, "mm", z=2)]
    cx = x + ROW_DISC + ROW_GAP
    prims.append(T(cx, tb, abbr_px, BOLD, TEXT, aw))
    cx += measure(aw, abbr_px, BOLD) + ROW_SCORE_GAP
    prims.append(T(cx, cy + cap(px) / 2, px, BOLD, TEXT, score))
    cx += measure(score, px, BOLD) + ROW_SCORE_GAP
    prims.append(T(cx, tb, abbr_px, BOLD, TEXT, hw))
    cx += measure(hw, abbr_px, BOLD) + ROW_GAP
    prims += [D(cx + ROW_DISC / 2, cy, ROW_DISC, hc),
              T(cx + ROW_DISC / 2, cy, ROW_DISC * 0.5, BOLD, "#ffffff", hm, "mm", z=2)]
    return prims, cx + ROW_DISC - x


def _row_status(a: Scoreboard, x: float, cy: float, spx: int, stacked: bool, note: bool) -> tuple[list[Prim], float]:
    """● P2 12:41 (· Power play), all in text, not text2, so it holds over bright art. Stacked: ● P2 over 12:41."""
    dot, dgap = spx * 0.3, spx * 0.2
    lead = (dot + dgap) if a.live else 0.0
    sp = measure(" ", spx, SEMIBOLD)
    prims: list[Prim] = []
    if stacked:
        line = (cap(spx) * 2 + spx * 0.45) / 2  # half the two-line block
        b0, b1 = cy - line + cap(spx), cy + line
        if a.live:
            prims.append(D(x + dot / 2, b0 - cap(spx) / 2, dot, RED))
        prims += [T(x + lead, b0, spx, SEMIBOLD, TEXT, a.period), T(x, b1, spx, SEMIBOLD, TEXT, a.clock)]
        return prims, max(lead + measure(a.period, spx, SEMIBOLD), measure(a.clock, spx, SEMIBOLD))
    base = cy + cap(spx) / 2
    if a.live:
        prims.append(D(x + dot / 2, cy, dot, RED))
    cx = x + lead
    prims.append(T(cx, base, spx, SEMIBOLD, TEXT, a.period))
    cx += measure(a.period, spx, SEMIBOLD) + sp
    prims.append(T(cx, base, spx, SEMIBOLD, TEXT, a.clock))
    cx += measure(a.clock, spx, SEMIBOLD)
    if note:
        sep = " · "
        prims.append(T(cx, base, spx, MEDIUM, TEXT2, sep))
        cx += measure(sep, spx, MEDIUM)
        prims.append(T(cx, base, spx, SEMIBOLD, GOLD, a.note))
        cx += measure(a.note, spx, SEMIBOLD)
    return prims, cx - x


def draw_score_row(a: Scoreboard, x: float, y: float, w: float, h: float, px: int) -> Drawn:
    """The one-row scorebug. The first variant that fits: with the note, inline status at the secondary size,
    then smaller abbreviations and status, then the status stacked in two lines."""
    cy = y + h / 2
    sec = round(px * SECONDARY)
    small = round(px * 0.77)
    variants = [(sec, small, False, True)] if a.note else []
    variants += [(sec, sec, False, False), (sec, small, False, False), (small, small, False, False),
                 (sec, small, True, False), (small, small, True, False)]
    for i, (abbr_px, spx, stacked, note) in enumerate(variants):
        teams, tw = _row_teams(a, x, cy, px, abbr_px)
        status, sw = _row_status(a, x + tw + ROW_STATUS_GAP, cy, spx, stacked, note)
        if tw + ROW_STATUS_GAP + sw <= w or i == len(variants) - 1:
            return Drawn(tuple(teams + status), tw + ROW_STATUS_GAP + sw)
    raise AssertionError("unreachable")


def draw_activity(a: Activity, now: datetime, x: float, y: float, w: float, h: float, px: int,
                  score_row: bool = False) -> Drawn:
    if isinstance(a, RainNextHour):
        return draw_rain(a, now, x, y, w, h, px)
    if isinstance(a, Scoreboard):
        return (draw_score_row if score_row else draw_score)(a, x, y, w, h, px)
    return draw_note(a, x, y, w, h, px)


# ---- the header ----------------------------------------------------------------------------------------

def widest_clock(clock: str, px: int) -> float:
    """The clock's slot: its hour as shown, then the widest digits, so the activity only moves when the
    hour gains or loses a digit (the info card's _widest_clock rule)."""
    hour = clock.split(":")[0]
    widest = max(measure(c, px, CLOCK.weight) for c in "0123456789")
    return measure(hour, px, CLOCK.weight) + measure(":", px, CLOCK.weight) + 2 * widest


def header(base: Image.Image, d: Direction, clock: str | None, activity: Activity | None,
           now: datetime) -> Image.Image:
    if d.style == "island":
        return ios.header(base, clock, activity, now)
    px, clock_base = d.clock
    top, h = d.band
    glyphs: list[Prim] = []  # haloed
    clock_prims: list[Prim] = []
    if clock is not None:
        if activity is None:
            clock_prims.append(T(FRAME / 2, clock_base, px, CLOCK.weight, TEXT, clock, "ms"))
        else:
            clock_prims.append(T(MARGIN, clock_base, px, CLOCK.weight, TEXT, clock))
    out = base
    if activity is None:
        return paint(halo(out, clock_prims), clock_prims)
    x0 = MARGIN
    extra: list[Prim] = []
    if clock is not None:
        x0 = MARGIN + widest_clock(clock, px) + d.gap
        if d.divider:
            cap_top = clock_base - cap(px)
            extra.append(R(x0, cap_top - 6, 2, cap(px) + 12, 1, TEXT, 0.28))
            x0 += 2 + d.gap
    one_row = d.score_row and isinstance(activity, Scoreboard)
    inset = 0 if d.style != "pill" else d.pill_pad + ROW_INSET if one_row else round(d.pill_pad + h * 0.28)
    # ^ clear of the capsule's curve; a one-row activity sits near its middle, where the curve is nearly vertical
    w = FRAME - MARGIN - x0 - 2 * inset
    drawn = draw_activity(activity, now, x0 + inset, top, w, h, d.px, d.score_row)
    if d.style == "pill":
        right = FRAME - MARGIN if clock is None else round(x0 + drawn.w + 2 * inset)  # clock off: full width
        box = (round(x0), top - d.pill_pad, right, top + h + d.pill_pad)
        out = halo(out, clock_prims)
        out = frost(out, box, d.pill_tint)
        return paint(out, [*clock_prims, *drawn.prims])
    glyphs = [*clock_prims, *extra, *drawn.prims]
    return paint(halo(out, glyphs), glyphs)


# ---- the sources: real renderers, own clock suppressed -------------------------------------------------

def _is_clock(op: object) -> bool:
    if isinstance(op, Halo):
        return _is_clock(op.text)
    return isinstance(op, Text) and op.size == CLOCK.size and op.base == CLOCK.base


def _suppress_clocks() -> None:
    """Every source keeps its body and drops its clock; the header draws the one clock."""
    np_paint = np_render._paint
    np_render._paint = lambda canvas, ops, *a, **kw: np_paint(canvas, [o for o in ops if not _is_clock(o)], *a, **kw)
    for mod in (delivery_render, progress_render):
        orig = mod.paint_op
        mod.paint_op = (lambda o: lambda frame, op, k: None if _is_clock(op) else o(frame, op, k))(orig)
    render.wall_clock = lambda *_: None  # the info card: no clock in its title row
    panel_render._clock = lambda *_: None


@dataclass(frozen=True)
class Source:
    key: str
    label: str
    image: Image.Image
    clock: str
    now: datetime
    shift: bool = False  # the info card's body moves down under the header
    dropped: dict[int, Image.Image] = field(default_factory=dict)  # square NP art moved down, by drop


def _plain_stream(picture: Image.Image) -> Image.Image:
    """A plain camera stream: the video's centred square with the stream overlay's top scrim."""
    frame = _square(picture).convert("RGB").resize((FRAME, FRAME), Image.LANCZOS)
    scrim = panel_render._scrim()
    mask = Image.new("L", (FRAME, FRAME), 0)
    mask.paste(scrim, (0, 0))
    return over(frame, BG, mask)


def sources() -> dict[str, Source]:
    _suppress_clocks()
    import card_scenes as cs
    import np_scenes as ns

    np_now = ns.NOW.astimezone(ns.TZ)
    card_now = cs.NOW.astimezone(cs.TZ)
    near_now = cs.D_NOW["near"].astimezone(cs.TZ)
    chamber = Image.open(ROOT / "tests" / "fixtures" / "chamber-bright.png").convert("RGB")

    def np(name: str) -> Image.Image:
        return ns.render_np_scene(ns.NP_SCENES[name]).image.convert("RGB")

    def np_dropped(name: str, drop: int) -> Image.Image:
        """The same scene with the square art's top moved down (patched for this render only)."""
        art = np_layout.ART
        np_layout.ART = replace(art, top=art.top + drop)
        try:
            return np(name)
        finally:
            np_layout.ART = art

    drops = {d.art_drop for d in DIRECTIONS if d.art_drop}

    def card(name: str) -> Image.Image:
        return cs.render_scene(cs.SCENES[name]).image.convert("RGB")

    return {s.key: s for s in (
        Source("np-landscape", "Now Playing · landscape bleed", np("np-tv"), "9:14", np_now),
        Source("np-poster", "Now Playing · portrait bleed-under", np("np-poster"), "9:14", np_now),
        Source("np-square", "Now Playing · square art", np("np-music"), "9:14", np_now,
               dropped={k: np_dropped("np-music", k) for k in drops}),
        Source("info", "Info card", card("nomap-many"), "7:30", card_now, shift=True),
        Source("delivery", "Delivery card", card("delivery-near"), wall_clock(near_now, cs.TZ), near_now),
        Source("progress", "Progress card · camera", card("progress-camera"), "7:30", card_now),
        Source("stream", "Camera stream", _plain_stream(chamber), "7:30", card_now),
        Source("stream-panel", "Stream + progress panel",
               cs.render_panel_scene(cs.PANEL_SCENES["panel-bright"]).image.convert("RGB"), "7:30", card_now),
    )}


def body(src: Source, d: Direction) -> Image.Image:
    """The source's frame; the info card's body moved down to clear the shared header."""
    if d.art_drop in src.dropped:
        return src.dropped[d.art_drop]
    if not src.shift:
        return src.image
    bbox = ImageChops.difference(src.image, Image.new("RGB", src.image.size, _rgb(BG))).getbbox()
    top = ios.TEXT_TOP if d.style == "island" else header_bottom(d) + 8
    dy = max(0, top - (bbox[1] if bbox else 0))
    out = Image.new("RGB", src.image.size, _rgb(BG))
    out.paste(src.image.crop((0, 0, FRAME, FRAME - dy)), (0, dy))
    return out


# ---- shots and sheets ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Shot:
    key: str
    source: str
    activity: Activity | None
    clock_on: bool = True
    clock: str | None = None  # overrides the source's time


    def label(self, srcs: dict[str, Source]) -> str:
        what = {RainNextHour: "Rain", Scoreboard: "Score", Note: "Text"}.get(type(self.activity), "No activity")
        clock = "" if self.clock_on else " · clock off"
        at = f" · {self.clock}" if self.clock else ""
        return f"{what} · {srcs[self.source].label}{clock}{at}"


SHOTS = (
    Shot("idle-np-landscape", "np-landscape", None),
    Shot("idle-np-poster", "np-poster", None),
    Shot("idle-info", "info", None),
    Shot("idle-delivery", "delivery", None),
    Shot("idle-progress", "progress", None),
    Shot("idle-stream", "stream", None),
    Shot("rain-np-poster", "np-poster", RAIN_FIX),
    Shot("rain-delivery", "delivery", RAIN_FIX),
    Shot("rain-stream", "stream", RAIN_FIX),
    Shot("score-np-landscape", "np-landscape", SCORE_FIX),
    Shot("score-info", "info", SCORE_FIX),
    Shot("score-stream", "stream", SCORE_FIX),
    Shot("text-np-square", "np-square", NOTE_FIX),
    Shot("text-progress", "progress", NOTE_FIX),
    Shot("text-stream-panel", "stream-panel", NOTE_FIX),
    Shot("clock-off-rain-stream", "stream", RAIN_FIX, clock_on=False),
    Shot("clock-off-score-np-landscape", "np-landscape", SCORE_FIX, clock_on=False),
)
COMPARE = ("rain-np-poster", "score-np-landscape", "text-np-square", "clock-off-rain-stream",
           "clock-off-score-np-landscape")


def shot(s: Shot, d: Direction, srcs: dict[str, Source]) -> Image.Image:
    src = srcs[s.source]
    return header(body(src, d), d, (s.clock or src.clock) if s.clock_on else None, s.activity, src.now)


TILE, PAD, LABEL, TITLE_H = 400, 20, 44, 120


def _caption(draw: ImageDraw.ImageDraw, x: float, y: float, s: str, px: int, colour: str, weight: int = SEMIBOLD) -> None:
    draw.text((x, y), s, font=load_font(weight, px), fill=_rgb(colour), anchor="ls")


def sheet(title: str, subtitle: str, tiles: Sequence[tuple[str, Image.Image]], cols: int) -> Image.Image:
    rows = math.ceil(len(tiles) / cols)
    w = cols * TILE + (cols + 1) * PAD
    h = TITLE_H + rows * (TILE + LABEL) + (rows + 1) * PAD
    out = Image.new("RGB", (w, h), (24, 24, 28))
    draw = ImageDraw.Draw(out)
    _caption(draw, PAD, 56, title, 40, TEXT, BOLD)
    _caption(draw, PAD, 98, subtitle, 24, TEXT2, MEDIUM)
    for i, (label, im) in enumerate(tiles):
        x = PAD + (i % cols) * (TILE + PAD)
        y = TITLE_H + PAD + (i // cols) * (TILE + LABEL + PAD)
        out.paste(im.resize((TILE, TILE), Image.LANCZOS), (x, y))
        _caption(draw, x, y + TILE + 30, ellipsize(label, 20, MEDIUM, TILE), 20, TEXT2, MEDIUM)
    return out


CROPS = ("rain-np-poster", "rain-delivery", "rollover-rain-stream", "score-np-landscape", "score-info",
         "rollover-score-stream", "text-np-square", "text-stream-panel", "clock-off-rain-stream",
         "clock-off-score-np-landscape", "idle-np-landscape")
EXTRA = (  # crop sheet only: the hour gains a digit, so the clock slot widens and the island narrows
    Shot("rollover-rain-stream", "stream", RAIN_FIX, clock="12:14"),
    Shot("rollover-score-stream", "stream", SCORE_FIX, clock="12:14"),
)
CROP_H, CROP_LABEL = 270, 40


def crop_sheet(title: str, rows: Sequence[tuple[str, Image.Image]]) -> Image.Image:
    """The header of each shot at 1:1 frame pixels."""
    h = TITLE_H + len(rows) * (CROP_LABEL + CROP_H + PAD) + PAD
    out = Image.new("RGB", (FRAME + 2 * PAD, h), (24, 24, 28))
    draw = ImageDraw.Draw(out)
    _caption(draw, PAD, 56, title, 40, TEXT, BOLD)
    _caption(draw, PAD, 98, f"Frame pixels at 1:1 (rows 0–{CROP_H} of the 1088 × 1088 frame)", 24, TEXT2, MEDIUM)
    for i, (label, im) in enumerate(rows):
        y = TITLE_H + PAD + i * (CROP_LABEL + CROP_H + PAD)
        _caption(draw, PAD, y + 28, label, 22, TEXT2, MEDIUM)
        out.paste(im.crop((0, 0, FRAME, CROP_H)), (PAD, y + CROP_LABEL))
    return out


def padding_report(shots: Sequence[Shot], srcs: dict[str, Source]) -> None:
    """Prints the measured ink insets of every ios scene as a Markdown table (see padding.py)."""
    print(f"| Scene | Top | Bottom | Left | Right | Curve | ≥ {ios.INSET_V} / {ios.EDGE} |")
    print("|---|---|---|---|---|---|---|")
    for s in shots:
        src = srcs[s.source]
        i = padding.insets(s.activity, (s.clock or src.clock) if s.clock_on else None, src.now)  # type: ignore[arg-type]
        print(f"| {s.label(srcs)} | {i.top:.0f} | {i.bottom:.0f} | {i.left:.0f} | {i.right:.0f} | {i.curve:.0f} "
              f"| {'ok' if i.ok() else 'FAIL'} |")


def main(out_dir: Path, keys: Sequence[str]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    srcs = sources()
    dirs = [d for d in DIRECTIONS if d.key in keys]
    rendered: dict[tuple[str, str], Image.Image] = {}
    for d in dirs:
        for s in SHOTS:
            im = shot(s, d, srcs)
            rendered[(d.key, s.key)] = im
            im.save(out_dir / f"{d.key}-{s.key}.png", optimize=True)
        tiles = [(s.label(srcs), rendered[(d.key, s.key)]) for s in SHOTS]
        sheet(f"{d.key} · {d.name}", d.blurb, tiles, 4).save(out_dir / f"contact-{d.key}.png", optimize=True)
    if "ios" in keys:
        d = next(d for d in DIRECTIONS if d.key == "ios")
        extra = {s.key: (s, shot(s, d, srcs)) for s in EXTRA}
        byk = {s.key: (s, rendered[(d.key, s.key)]) for s in SHOTS} | extra
        rows = [(byk[k][0].label(srcs), byk[k][1]) for k in CROPS]
        crop_sheet("ios · the header at 1:1", rows).save(out_dir / "crops-ios.png", optimize=True)
        padding_report([byk[k][0] for k in byk if byk[k][0].activity is not None], srcs)
    if len(dirs) > 1:
        names = " vs ".join(d.key for d in dirs)
        tiles = [(f"{d.key} — {next(s for s in SHOTS if s.key == k).label(srcs)}", rendered[(d.key, k)])
                 for k in COMPARE for d in dirs]
        sheet(f"Live activity header: {names}", "Same input per row; one column per direction", tiles,
              len(dirs)).save(out_dir / "compare.png", optimize=True)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "."), sys.argv[2:] or ("Bplus", "ios"))
