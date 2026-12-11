"""Direction `ios`: a Lock Screen clock with a Dynamic Island beside it. Not production code.

Idle, the clock is centred like the Lock Screen's. When an activity starts, the clock moves to the margin and an
island (an opaque black capsule with a tinted key line, as the Dynamic Island draws in dark mode) fills the rest of
the row to the right margin. Content inside the island follows the Live Activity rules: at least INSET_V of ink
inset top and bottom, at least the concentric inner radius + 12 from either end, medium-or-heavier type, tabular
figures. padding.py measures it. See README.md.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from activities import CHART_MAX_MM, HEAVY_MM, LIGHT_MM, Activity, Note, RainNextHour, Scoreboard, rain_facts
from glyphs import cloud_rain, crest, garage
from PIL import Image, ImageChops
from prims import (
    BOLD, FRAME, MARGIN, SEMIBOLD, D, P, Prim, R, T, cap, ellipsize, figure_w, halo, mask, measure, numeric,
    numeric_w, over, paint,
)

from director.card.layout import GOLD, TEXT
from director.card.render import _rgb

# ---- tokens --------------------------------------------------------------------------------------------

LABEL = TEXT  # label
SECONDARY = "#8e8e93"  # secondaryLabel (#ebebf5 at 60 %) on the island's black
GUIDE = "#ebebf5"  # chart guides, at low opacity
ISLAND = "#000000"
RED, CYAN, BLUE, INDIGO = "#ff4245", "#3cd3fe", "#0091ff", "#6d7cff"  # iOS 26 dark system colours
BAND_HUES = {"Light": CYAN, "Moderate": BLUE, "Heavy": INDIGO}

CLOCK_PX, CLOCK_BASE = 110, 140  # 600 weight; cap top 60, as today
CAP_MID = CLOCK_BASE - cap(CLOCK_PX) / 2  # 100: the island centres on the clock's cap
H = 148  # island height
RADIUS = H / 2  # a capsule
TOP = round(CAP_MID - H / 2)  # 26 → bottom 174
GAP = 32  # clock slot → island
INSET_V = 24  # the least ink inset, top and bottom: cap height or descender to the island's edge
INNER_R = RADIUS - INSET_V  # the concentric inner shape's corner radius
EDGE = round(INNER_R + 12)  # every element starts this far in from either end of the island
SYMBOL = 60  # leading symbol
HEADER_BOTTOM = TOP + H + 16  # 190: what every layout reserves; NP's square art starts here
TEXT_TOP = HEADER_BOTTOM + 24  # 214: a text body's first cap line (the info card)

# Type scale (px). Title, body, footnote and caption at 600 (SemiBold), the hero numerals at 700 (Bold)
HERO, TITLE, BODY, FOOTNOTE, CAPTION = 76, 52, 44, 40, 34
LINE_GAP = 16  # title cap block → body cap block
DESCENDER = 0.21  # Inter's y/g descender, per px
KEYLINE = 2  # px, inside the capsule's edge
CHART_GAP = 32  # headline → chart
AXIS_GAP = 16  # the least space between two axis labels
DOT = 3  # chart guide dots
CHART_MIN, CHART_SYMBOL, CHART_LONG = 170, 300, 420  # chart widths that the headline tiers must leave


@dataclass(frozen=True)
class Island:
    x0: float
    x1: float
    top: float = TOP
    h: float = H

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def cy(self) -> float:
        return self.top + self.h / 2

    def lines(self) -> tuple[float, float]:
        """Baselines of a title over a body line: the ink block, cap top to the body's descender, centred."""
        block = cap(TITLE) + LINE_GAP + cap(BODY) + DESCENDER * BODY
        b1 = self.cy - block / 2 + cap(TITLE)
        return b1, b1 + LINE_GAP + cap(BODY)


Fill = tuple[Image.Image, Image.Image]  # (mask, colour image), both frame-size


@dataclass(frozen=True)
class Content:
    prims: Sequence[Prim]
    keyline: str = LABEL
    keyline_alpha: float = 0.22
    under: Sequence[Prim] = ()  # painted before fills (chart guides)
    fills: Sequence[Fill] = ()
    glow: Callable[[Image.Image, Image.Image], Image.Image] | None = None  # (frame, capsule mask) → frame
    meta: dict[str, object] = field(default_factory=dict)


# ---- rain: headline left, next-hour chart right ----------------------------------------------------------

def _band_y(v: float) -> float:
    """Intensity → chart height (0–1), the three bands evenly stacked: light, moderate, heavy."""
    if v <= 0:
        return 0.0
    if v < LIGHT_MM:
        return v / LIGHT_MM / 3
    if v < HEAVY_MM:
        return (1 + (v - LIGHT_MM) / (HEAVY_MM - LIGHT_MM)) / 3
    return (2 + min(1.0, (v - HEAVY_MM) / (CHART_MAX_MM - HEAVY_MM))) / 3


def _smooth(mm: Sequence[float], sigma: float = 1.1) -> list[float]:
    """Gaussian smoothing that keeps dry minutes dry, so the curve starts where the rain does."""
    k = [math.exp(-(i / sigma) ** 2 / 2) for i in range(-3, 4)]
    out = []
    for i, v in enumerate(mm):
        if v <= 0:
            out.append(0.0)
            continue
        acc = [(w, mm[i + j - 3]) for j, w in enumerate(k) if 0 <= i + j - 3 < len(mm) and mm[i + j - 3] > 0]
        out.append(sum(w * x for w, x in acc) / sum(w for w, _ in acc))
    return out


def _spline(pts: Sequence[tuple[float, float]], steps: int = 6) -> list[tuple[float, float]]:
    out = [pts[0]]
    for i in range(len(pts) - 1):
        p0, p1, p2 = pts[max(i - 1, 0)], pts[i], pts[i + 1]
        p3 = pts[min(i + 2, len(pts) - 1)]
        for s in range(1, steps + 1):
            t = s / steps
            out.append(tuple(0.5 * (2 * p1[c] + (p2[c] - p0[c]) * t
                                    + (2 * p0[c] - 5 * p1[c] + 4 * p2[c] - p3[c]) * t * t
                                    + (3 * p1[c] - p0[c] - 3 * p2[c] + p3[c]) * t ** 3) for c in (0, 1)))
    return out


def _gradient(y0: float, y1: float, stops: Sequence[tuple[float, str]]) -> Image.Image:
    """A frame-size image whose rows run through the stops from y1 (0) up to y0 (1)."""
    rows = max(1, round(y1 - y0))
    strip = Image.new("RGB", (1, rows))
    for r in range(rows):
        f = 1 - r / max(rows - 1, 1)
        pairs = list(zip(stops, stops[1:]))
        (fa, ca), (fb, cb) = next(((a, b) for a, b in pairs if a[0] <= f <= b[0]), pairs[-1])
        t = 0 if fb == fa else (f - fa) / (fb - fa)
        strip.putpixel((0, r), tuple(round(x + (y - x) * t) for x, y in zip(_rgb(ca), _rgb(cb))))
    out = Image.new("RGB", (FRAME, FRAME))
    out.paste(strip.resize((FRAME, rows)), (0, round(y0)))
    return out


def _chart(a: RainNextHour, x0: float, x1: float, top: float, base: float, label_base: float,
           labels: Sequence[str]) -> tuple[list[Prim], list[Prim], list[Fill]]:
    """The next hour as a smooth area, coloured by band height, over dotted band guides and a time axis."""
    w, h = x1 - x0, base - top
    vals = _smooth(a.mm)
    n = len(vals)
    pts = [(x0, base)] + [(x0 + (i + 0.5) / n * w, base - h * _band_y(v)) for i, v in enumerate(vals)] + [(x1, base)]
    curve = [(x, min(base, max(top, y))) for x, y in _spline(pts)]
    area = P(tuple(curve), "#ffffff")
    under: list[Prim] = []
    for f in (1 / 3, 2 / 3):  # the band boundaries: light | moderate | heavy
        under += [D(x, base - h * f, DOT, GUIDE, 0.26) for x in _dots(x0 + DOT / 2, x1 - DOT / 2, 11)]
    under.append(R(x0, base - 1, w, 2, 1, GUIDE, 0.38))
    under += [R(x0 + w * q - 1, base + 1, 2, 7, 1, GUIDE, 0.38) for q in (0.25, 0.5, 0.75)]
    fill = (mask([area]), _gradient(top, base, ((0, CYAN), (0.36, BLUE), (0.72, INDIGO), (1, INDIGO))))
    anchors = ("ls", "ms", "rs") if len(labels) == 3 else ("ls", "rs")
    xs = {"ls": x0, "ms": (x0 + x1) / 2, "rs": x1}
    text = [T(xs[an], label_base, CAPTION, SEMIBOLD, SECONDARY, s, an) for s, an in zip(labels, anchors)]
    return under, text, [fill]


def _dots(x0: float, x1: float, step: float) -> list[float]:
    n = int((x1 - x0) // step)
    pad = (x1 - x0 - n * step) / 2
    return [x0 + pad + i * step for i in range(n + 1)]


def _rain_heads(a: RainNextHour, start: int | None) -> tuple[str, str, str]:
    """Long, short and terse headlines: rain on the way, or rain now and when it stops."""
    if start is None:
        return ("No rain for the next hour",) * 3
    if start > 0:
        return f"Rain starting in {start} min", f"Rain in {start} min", f"In {start} min"
    stop = next((i for i, v in enumerate(a.mm) if v <= 0), None)
    if stop is None:
        return ("Rain for the next hour",) * 2 + ("Rain all hour",)
    return f"Rain stopping in {stop} min", f"Rain stopping in {stop} min", f"Stops in {stop} min"


def rain(a: RainNextHour, isl: Island, now: datetime) -> Content:
    f = rain_facts(a, now)
    long, short, terse = _rain_heads(a, f.start)
    sub = f"{f.level} by {f.peak_at}"
    b1, b2 = isl.lines()
    # The first that leaves the chart its width: long + symbol, short + symbol, short alone, terse alone
    for head, symbol, need in ((long, True, CHART_LONG), (short, True, CHART_SYMBOL), (short, False, CHART_MIN),
                               (terse, False, 0)):
        tx = isl.x0 + EDGE + (SYMBOL + 22 if symbol else 0)
        text_w = max(measure(head, TITLE, SEMIBOLD), measure(sub, BODY, SEMIBOLD))
        cx0, cx1 = tx + text_w + CHART_GAP, isl.x1 - EDGE
        if cx1 - cx0 >= need:
            break
    level_w = measure(f.level, BODY, SEMIBOLD)
    prims: list[Prim] = cloud_rain(isl.x0 + EDGE + SYMBOL / 2, isl.cy, SYMBOL, LABEL, BLUE) if symbol else []
    prims += [T(tx, b1, TITLE, SEMIBOLD, LABEL, head),
              T(tx, b2, BODY, SEMIBOLD, BAND_HUES[f.level], f.level),  # the word is the chart's legend
              T(tx + level_w, b2, BODY, SEMIBOLD, SECONDARY, sub[len(f.level):])]
    axis = ("Now", "30m", "60m")
    three = cx1 - cx0 >= sum(measure(s, CAPTION, SEMIBOLD) for s in axis) + 2 * AXIS_GAP
    labels = axis if three else ("Now", "60m")
    under, text, fills = _chart(a, cx0, cx1, b1 - cap(TITLE), b2 - cap(CAPTION) - 12, b2, labels)
    return Content(prims + text, BLUE, 0.45, under, fills, meta={"head": head, "chart": round(cx1 - cx0)})


# ---- score: away | status | home, mirrored like Apple Sports ---------------------------------------------

CREST = 64
CREST_W = 0.84 * CREST  # the shield spans 0.08–0.92 of its box
SCORE_CLEAR = 20  # min space between a score and the status block


def _side(abbr: str, colour: str, score: int, cx: float, cy: float, sign: int,
          show_abbr: bool) -> tuple[list[Prim], float]:
    """One team, from its end-cap centre inwards: crest, abbreviation, score. Returns the prims and the inner edge."""
    out = crest(cx, cy, CREST, abbr, colour)
    x = cx + sign * (CREST_W / 2 + 16)
    if show_abbr:
        out.append(T(x, cy + cap(FOOTNOTE) / 2, FOOTNOTE, SEMIBOLD, SECONDARY, abbr, "ls" if sign > 0 else "rs"))
        x += sign * (measure(abbr, FOOTNOTE, SEMIBOLD) + 20)
    s = str(score)
    out += numeric(x, cy + cap(HERO) / 2, HERO, BOLD, LABEL, s, "l" if sign > 0 else "r")
    return out, x + sign * numeric_w(s, HERO, BOLD)


def _status(a: Scoreboard, mid: float, cy: float, wide: bool) -> tuple[list[Prim], float]:
    """● P2 over the game clock; wide (clock off): ● P2  12:41 over the note in gold. Centred on mid."""
    px, dot, dgap, sep = FOOTNOTE, 14, 10, 18
    period_w = measure(a.period, px, SEMIBOLD)
    w1 = dot + dgap + period_w + (sep + numeric_w(a.clock, px, SEMIBOLD) if wide else 0)
    below = (a.note, GOLD) if wide and a.note else None if wide else (a.clock, SECONDARY)
    block = cap(px) * 2 + LINE_GAP if below else cap(px)
    b1 = cy - block / 2 + cap(px)
    x = mid - w1 / 2
    out: list[Prim] = [D(x + dot / 2, b1 - cap(px) / 2, dot, RED)] if a.live else []
    out.append(T(x + dot + dgap, b1, px, SEMIBOLD, LABEL, a.period))
    if wide:
        out += numeric(x + dot + dgap + period_w + sep, b1, px, SEMIBOLD, SECONDARY, a.clock)
    if below is None:
        return out, w1
    text, colour = below
    b2 = b1 + LINE_GAP + cap(px)
    if colour == SECONDARY:  # the game clock: tabular, so it doesn't jitter as it counts down
        out += numeric(mid, b2, px, SEMIBOLD, colour, text, "m")
        return out, max(w1, numeric_w(text, px, SEMIBOLD))
    out.append(T(mid, b2, px, SEMIBOLD, colour, text, "ms"))
    return out, max(w1, measure(text, px, SEMIBOLD))


Glow = Callable[[Image.Image, Image.Image], Image.Image]  # (frame, capsule mask) → frame


def _team_glow(colours: tuple[str, str], reach: float, strength: float) -> Glow:
    """Each end of the island takes a wash of its team's colour, fading to black by `reach` of the width."""
    def glow(frame: Image.Image, capsule: Image.Image) -> Image.Image:
        box = capsule.getbbox()
        if box is None:
            return frame
        x0, _, x1, _ = box
        w = x1 - x0
        ramp = Image.new("L", (w, 1))
        colour = Image.new("RGB", frame.size)
        for i in range(w):
            u = i / max(w - 1, 1)
            d = min(u, 1 - u) / reach
            ramp.putpixel((i, 0), round(255 * strength * max(0.0, 1 - d) ** 1.6))
        alpha = Image.new("L", frame.size, 0)
        alpha.paste(ramp.resize((w, frame.height)), (x0, 0))
        colour.paste(Image.new("RGB", (w // 2, frame.height), _rgb(colours[0])), (x0, 0))
        colour.paste(Image.new("RGB", (w - w // 2, frame.height), _rgb(colours[1])), (x0 + w // 2, 0))
        return over(frame, colour, ImageChops.multiply(alpha, capsule))
    return glow


def score(a: Scoreboard, isl: Island, wide: bool) -> Content:
    (aw, _, ac, asc), (hw, _, hc, hsc) = a.teams
    cy, mid = isl.cy, (isl.x0 + isl.x1) / 2
    status, sw = _status(a, mid, cy, wide)
    for show_abbr in (True, False):  # abbreviations go first when the row is tight
        left, lx = _side(aw, ac, asc, isl.x0 + EDGE + CREST_W / 2, cy, 1, show_abbr)
        right, rx = _side(hw, hc, hsc, isl.x1 - EDGE - CREST_W / 2, cy, -1, show_abbr)
        if mid - sw / 2 - lx >= SCORE_CLEAR and rx - (mid + sw / 2) >= SCORE_CLEAR:
            break
    return Content(left + right + status, LABEL, 0.18, glow=_team_glow((ac, hc), 0.42, 0.34),
                   meta={"abbr": show_abbr})


# ---- text: symbol, title over subtitle -----------------------------------------------------------------

def note(a: Note, isl: Island) -> Content:
    b1, b2 = isl.lines()
    tx = isl.x0 + EDGE + SYMBOL + 22
    tw = isl.x1 - EDGE - tx
    return Content([*garage(isl.x0 + EDGE + SYMBOL / 2, isl.cy, SYMBOL, a.accent, ISLAND),
                    T(tx, b1, TITLE, SEMIBOLD, LABEL, ellipsize(a.title, TITLE, SEMIBOLD, tw)),
                    T(tx, b2, BODY, SEMIBOLD, SECONDARY, ellipsize(a.detail, BODY, SEMIBOLD, tw))], a.accent, 0.40)


# ---- the header ----------------------------------------------------------------------------------------

def widest_clock(clock: str) -> float:
    """The clock's slot: its hour as shown, then the widest digits, so the island only moves when the hour gains
    or loses a digit."""
    hour = clock.split(":")[0]
    return measure(hour, CLOCK_PX, SEMIBOLD) + measure(":", CLOCK_PX, SEMIBOLD) + 2 * figure_w(CLOCK_PX, SEMIBOLD)


def clock_prims(clock: str, centred: bool) -> list[Prim]:
    x = FRAME / 2 if centred else MARGIN
    return numeric(x, CLOCK_BASE, CLOCK_PX, SEMIBOLD, LABEL, clock, "m" if centred else "l", tabular=False)


def outline(isl: Island, steps: int = 48) -> list[tuple[float, float]]:
    """The capsule's outline, clockwise from the top of the right end."""
    x0, x1, r, cy = isl.x0, isl.x1, isl.h / 2, isl.cy
    arc = [math.pi * (i / steps - 0.5) for i in range(steps + 1)]  # top → bottom round the right end
    return ([(x1 - r + r * math.cos(t), cy + r * math.sin(t)) for t in arc]
            + [(x0 + r - r * math.cos(t), cy - r * math.sin(t)) for t in arc])


def _shape(isl: Island) -> Image.Image:
    return mask([P(tuple(outline(isl)), ISLAND)])


def _keyline(isl: Island) -> Image.Image:
    inner = Island(isl.x0 + KEYLINE, isl.x1 - KEYLINE, isl.top + KEYLINE, isl.h - 2 * KEYLINE)
    return ImageChops.subtract(_shape(isl), _shape(inner))


def content(activity: Activity, isl: Island, now: datetime, wide: bool) -> Content:
    if isinstance(activity, RainNextHour):
        return rain(activity, isl, now)
    if isinstance(activity, Scoreboard):
        return score(activity, isl, wide)
    return note(activity, isl)


def header(base: Image.Image, clock: str | None, activity: Activity | None, now: datetime) -> Image.Image:
    if activity is None:
        prims = clock_prims(clock, centred=True) if clock else []
        return paint(halo(base, prims), prims)
    clk = clock_prims(clock, centred=False) if clock else []
    x0 = MARGIN + widest_clock(clock) + GAP if clock else MARGIN
    isl = Island(x0, FRAME - MARGIN)
    c = content(activity, isl, now, wide=clock is None)
    capsule = _shape(isl)
    out = over(halo(base, clk), ISLAND, capsule)
    if c.glow:
        out = c.glow(out, capsule)
    out = over(out, c.keyline, _keyline(isl), c.keyline_alpha)
    out = paint(out, c.under)
    for m, colour in c.fills:
        out = over(out, colour, m)
    return paint(out, [*clk, *c.prims])
