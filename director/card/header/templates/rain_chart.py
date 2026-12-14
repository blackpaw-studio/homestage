"""The rain template's chart: the next hour as a smooth area coloured by band height, over dotted band guides and a
time axis. Everything is prims, so a chart hashes and paints like any other island content.

The area's gradient is a stack of thin horizontal slices of the same curve, each in its own colour: a `P` is a flat
colour, and a slice only overlaps its lower neighbour by a pixel, so the curve's edge is never painted twice over.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby

from director.card.fonts import SEMIBOLD
from director.card.header.shapes import D, P, Prim, R, T, rgb
from director.card.header.tokens import SECONDARY
from director.card.header.type import measure

LIGHT_MM, HEAVY_MM, CHART_MAX_MM = 1.0, 4.0, 8.0  # mm/h: the band edges, and the chart's full height
CYAN, BLUE, INDIGO = "#3cd3fe", "#0091ff", "#6d7cff"  # iOS dark system colours: light, moderate, heavy
BAND_HUES = {"Light": CYAN, "Moderate": BLUE, "Heavy": INDIGO}
GUIDE = "#ebebf5"  # guides and the axis, at low opacity
GRADIENT = ((0.0, CYAN), (0.36, BLUE), (0.72, INDIGO), (1.0, INDIGO))  # by height from the baseline
CAPTION = 34  # axis labels, px
AXIS_GAP = 16  # the least space between two axis labels
DOT, DOT_STEP = 3, 11  # a guide's dot and its pitch
SIGMA = 1.1  # Gaussian smoothing, in minutes
FLAT = 0.05  # px: a curve this close to the baseline is dry
SLICE = 3.0  # px of chart height per gradient slice
FILL_Z = 2  # slices are z FILL_Z, FILL_Z + 1, ...: later ones paint over the lower neighbour's overlap
MIN_CHART = 80  # px: narrower than this a chart says nothing, and the island leaves it out
AXIS = ("Now", "30m", "60m")
NARROW_AXIS = ("Now", "60m")


def band_name(mm: float) -> str:
    return "Heavy" if mm >= HEAVY_MM else "Moderate" if mm >= LIGHT_MM else "Light"


def band_height(mm: float) -> float:
    """Intensity → chart height (0–1), the three bands evenly stacked; past the top of the scale it stays put."""
    if mm <= 0:
        return 0.0
    if mm < LIGHT_MM:
        return mm / LIGHT_MM / 3
    if mm < HEAVY_MM:
        return (1 + (mm - LIGHT_MM) / (HEAVY_MM - LIGHT_MM)) / 3
    return (2 + min(1.0, (mm - HEAVY_MM) / (CHART_MAX_MM - HEAVY_MM))) / 3


def smooth(mm: Sequence[float], sigma: float = SIGMA) -> tuple[float, ...]:
    """Gaussian smoothing that keeps dry minutes dry, so the curve starts where the rain does."""
    reach = math.ceil(3 * sigma)
    kernel = [math.exp(-((i / sigma) ** 2) / 2) for i in range(-reach, reach + 1)]
    out = []
    for i, v in enumerate(mm):
        if v <= 0:
            out.append(0.0)
            continue
        near = [(w, mm[i + j - reach]) for j, w in enumerate(kernel)
                if 0 <= i + j - reach < len(mm) and mm[i + j - reach] > 0]
        out.append(sum(w * x for w, x in near) / sum(w for w, _ in near))
    return tuple(out)


def _spline(pts: Sequence[tuple[float, float]], steps: int = 6) -> list[tuple[float, float]]:
    """A Catmull-Rom curve through `pts`."""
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


def _clip(poly: Sequence[tuple[float, float]], y: float, keep_below: bool) -> list[tuple[float, float]]:
    """`poly` cut at the line `y` (y grows downward), keeping the part below it or above it."""
    def inside(p: tuple[float, float]) -> bool:
        return p[1] >= y if keep_below else p[1] <= y

    out: list[tuple[float, float]] = []
    for a, b in zip(poly, (*poly[1:], poly[0])):
        if inside(a):
            out.append(a)
        if inside(a) != inside(b):
            t = (y - a[1]) / (b[1] - a[1])
            out.append((a[0] + (b[0] - a[0]) * t, y))
    return out


def _colour_at(f: float) -> str:
    """The gradient's colour at `f` (0 at the baseline, 1 at the top)."""
    (fa, ca), (fb, cb) = next(((a, b) for a, b in zip(GRADIENT, GRADIENT[1:]) if a[0] <= f <= b[0]), GRADIENT[-2:])
    t = 0.0 if fb == fa else (f - fa) / (fb - fa)
    r, g, b = (round(x + (y - x) * t) for x, y in zip(rgb(ca), rgb(cb)))
    return f"#{r:02x}{g:02x}{b:02x}"


def step_curve(mm: Sequence[float], known: int, x0: float, x1: float, top: float,
               base: float) -> list[tuple[float, float]]:
    """The first `known` minutes of `mm` as a flat-topped step outline: each run of equal values is one flat step with
    vertical edges, so a 15-minute feed is drawn as the buckets it is, with no smoothing to suggest more precision."""
    w, h = x1 - x0, base - top
    n = len(mm)
    runs = [(k, sum(1 for _ in g)) for k, g in groupby(mm[:known])]
    out: list[tuple[float, float]] = []
    minute = 0
    for value, length in runs:
        y = min(base, max(top, base - h * band_height(value)))
        out += [(x0 + minute / n * w, y), (x0 + (minute + length) / n * w, y)]
        minute += length
    return out


def _area(mm: Sequence[float], known: int, x0: float, x1: float, top: float, base: float,
          stepped: bool = False) -> list[tuple[float, float]]:
    """The curve over the first `known` minutes of `mm`; past them the feed says nothing, so nothing is drawn and
    the area ends square at the last known minute."""
    if stepped:
        return step_curve(mm, known, x0, x1, top, base)
    w, h = x1 - x0, base - top
    n = len(mm)
    pts = [(x0, base)] + [(x0 + (i + 0.5) / n * w, base - h * band_height(v)) for i, v in enumerate(smooth(mm[:known]))]
    if known >= n:
        pts.append((x1, base))
    return [(x, min(base, max(top, y))) for x, y in _spline(pts)]


def _runs(curve: Sequence[tuple[float, float]], base: float) -> list[list[tuple[float, float]]]:
    """The stretches of `curve` that rise above the baseline, so a dry stretch gets no polygon at all."""
    return [list(run) for wet, run in groupby(curve, lambda p: p[1] < base - FLAT) if wet]


def _fill(curve: Sequence[tuple[float, float]], top: float, base: float) -> list[Prim]:
    height = base - top
    slices = max(1, round(height / SLICE))
    shapes = [[(run[0][0], base), *run, (run[-1][0], base)] for run in _runs(curve, base)]
    out: list[Prim] = []
    for k in range(slices):
        lo, hi = k / slices, (k + 1) / slices  # this slice spans heights lo..hi of the chart
        for shape in shapes:
            piece = _clip(_clip(shape, base - hi * height, keep_below=True), base - lo * height + (1 if k else 0),
                          keep_below=False)
            if len(piece) >= 3:
                out.append(P(tuple(piece), _colour_at((lo + hi) / 2), z=FILL_Z + k))
    return out


def axis_labels(width: float) -> tuple[str, ...]:
    """`Now · 30m · 60m`, or `Now · 60m` when the middle label would come within AXIS_GAP of either end's; none at
    all when even those two don't fit (the ticks still mark the quarter hours)."""
    if width < min_width():
        return ()
    now, mid, end = (measure(s, CAPTION, SEMIBOLD) for s in AXIS)
    room = width / 2 - mid / 2
    return AXIS if room - now >= AXIS_GAP and room - end >= AXIS_GAP else NARROW_AXIS


def min_width() -> float:
    """The narrowest chart that can carry its axis: `Now` and `60m` with their gap."""
    return sum(measure(s, CAPTION, SEMIBOLD) for s in NARROW_AXIS) + AXIS_GAP


def _guides(x0: float, x1: float, base: float, h: float) -> list[Prim]:
    n = int((x1 - x0 - DOT) // DOT_STEP)
    pad = (x1 - x0 - DOT - n * DOT_STEP) / 2
    xs = [x0 + DOT / 2 + pad + i * DOT_STEP for i in range(n + 1)]
    out: list[Prim] = [D(x, base - h * f, DOT, GUIDE, 0.26) for f in (1 / 3, 2 / 3) for x in xs]
    out.append(R(x0, base - 1, x1 - x0, 2, 1, GUIDE, 0.38))
    out += [R(x0 + (x1 - x0) * q - 1, base + 1, 2, 7, 1, GUIDE, 0.38) for q in (0.25, 0.5, 0.75)]
    return out


@dataclass(frozen=True)
class Chart:
    """The chart's prims by layer, so a test can look at the area or the axis alone."""

    guides: tuple[Prim, ...]  # dotted band guides, the baseline and its ticks
    area: tuple[Prim, ...]  # the gradient slices
    labels: tuple[T, ...]

    @property
    def prims(self) -> tuple[Prim, ...]:
        return (*self.guides, *self.area, *self.labels)


def chart(mm: Sequence[float], x0: float, x1: float, top: float, base: float, label_base: float,
          known: int | None = None, stepped: bool = False) -> Chart:
    """The next hour (`mm`, one value per minute, mm/h) between x0 and x1, the area filling `top`..`base`. Only
    the first `known` minutes (default all) are data; the guides and axis still span the hour. `stepped` draws the
    values as flat steps instead of a smoothed curve."""
    labels = axis_labels(x1 - x0)
    anchors = {"ls": x0, "ms": (x0 + x1) / 2, "rs": x1}
    keys = ("ls", "ms", "rs") if len(labels) == 3 else ("ls", "rs")
    text = tuple(T(anchors[k], label_base, CAPTION, SEMIBOLD, SECONDARY, s, k) for s, k in zip(labels, keys))
    curve = _area([v if v > 0 else 0.0 for v in mm], len(mm) if known is None else known, x0, x1, top, base,
                  stepped)
    return Chart(tuple(_guides(x0, x1, base, base - top)), tuple(_fill(curve, top, base)), text)
