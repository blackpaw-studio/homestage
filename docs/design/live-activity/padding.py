"""The measured padding check for the ios island: how far the content's ink sits from the island's edges.

For each scene it renders the island's content alone (no clock, no backdrop, no key line or team wash), takes the
ink (alpha > 25 %) and reports the least inset to the top, bottom, left and right edges and the least Euclidean
clearance to the curved outline. The rule (README): top and bottom ≥ INSET_V; left and right ≥ EDGE, which is the
concentric inner corner radius (RADIUS − INSET_V, the capsule's half-height less the inset) plus 12.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

import ios
from activities import Activity
from PIL import Image, ImageChops
from prims import FRAME, MARGIN, mask

INK = 64  # of 255


@dataclass(frozen=True)
class Insets:
    top: float
    bottom: float
    left: float
    right: float
    curve: float  # least distance from ink to the outline

    def ok(self) -> bool:
        return min(self.top, self.bottom) >= ios.INSET_V and min(self.left, self.right) >= ios.EDGE - 0.5


def _ink(c: ios.Content) -> Image.Image:
    ink = mask([*c.prims, *c.under])
    for m, _ in c.fills:
        ink = ImageChops.lighter(ink, m)
    return ink.point(lambda v: 255 if v > INK else 0)


def _extremes(ink: Image.Image) -> list[tuple[int, int]]:
    """The first and last ink pixel of every row and column: they include every vertex of the ink's convex hull,
    where the least distance to a convex outline is reached."""
    box = ink.getbbox()
    if box is None:
        return []
    x0, y0, x1, y1 = box
    px = ink.load()
    pts = []
    for y in range(y0, y1):
        xs = [x for x in range(x0, x1) if px[x, y]]
        if xs:
            pts += [(xs[0], y), (xs[-1], y)]
    for x in range(x0, x1):
        ys = [y for y in range(y0, y1) if px[x, y]]
        if ys:
            pts += [(x, ys[0]), (x, ys[-1])]
    return pts


def _to_segment(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def insets(activity: Activity, clock: str | None, now: datetime) -> Insets:
    x0 = MARGIN + ios.widest_clock(clock) + ios.GAP if clock else MARGIN
    isl = ios.Island(x0, FRAME - MARGIN)
    ink = _ink(ios.content(activity, isl, now, wide=clock is None))
    bx0, by0, bx1, by1 = ink.getbbox()
    edge = ios.outline(isl, steps=180)
    segs = list(zip(edge, edge[1:] + edge[:1], strict=True))
    # measured from each extreme pixel's centre, less the half pixel to its edge
    curve = min(_to_segment((x + 0.5, y + 0.5), a, b) for x, y in _extremes(ink) for a, b in segs) - 0.5
    return Insets(by0 - isl.top, isl.top + isl.h - by1, bx0 - isl.x0, isl.x1 - bx1, curve)
