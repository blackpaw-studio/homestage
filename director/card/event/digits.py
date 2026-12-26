"""Where the lanterns hang when they gather into an age.

Every digit is drawn as strokes in one box, `HEIGHT` tall, and its lanterns are spaced evenly along them. More digits
make a wider row; the lanterns never get smaller.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from itertools import accumulate, pairwise
from typing import NamedTuple

from director.card.event.geometry import CENTRE

TOP, HEIGHT = 204, 196
LANTERN_H = 37  # a gathered lantern's height
SPACING = 31.0  # between neighbours along a stroke
DIGIT_GAP = 62.0  # between the nearest lanterns of two digits
MAX_LANTERNS = 54
_STEPS = 60  # straight pieces per curve


class Point(NamedTuple):
    x: float
    y: float


Path = tuple[Point, ...]


def _line(*ends: tuple[float, float]) -> Path:
    return tuple(Point(*p) for p in ends)


def _arc(cx: float, cy: float, rx: float, ry: float, start: float, end: float) -> Path:
    """Degrees, clockwise on screen from the right."""
    angles = (math.radians(start + (end - start) * i / (_STEPS - 1)) for i in range(_STEPS))
    return tuple(Point(cx + rx * math.cos(a), cy + ry * math.sin(a)) for a in angles)


def _curve(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> Path:
    """A cubic Bézier."""
    def at(t: float) -> Point:
        u = 1 - t
        k = (u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3)
        return Point(*(sum(w * p[i] for w, p in zip(k, (a, b, c, d))) for i in (0, 1)))
    return tuple(at(i / (_STEPS - 1)) for i in range(_STEPS))


def _spread(path: Path, n: int) -> tuple[Point, ...]:
    """`n` points evenly along `path`, both ends included."""
    along = (0.0, *accumulate(math.dist(a, b) for a, b in pairwise(path)))
    points, piece = [], 0
    for k in range(n):
        want = along[-1] * k / (n - 1)
        while piece < len(path) - 2 and along[piece + 1] < want:
            piece += 1
        a, b = path[piece], path[piece + 1]
        u = (want - along[piece]) / (along[piece + 1] - along[piece])
        points.append(Point(a.x + (b.x - a.x) * u, a.y + (b.y - a.y) * u))
    return tuple(points)


def _hang(path: Path, first: bool = True, last: bool = True) -> tuple[Point, ...]:
    """Lanterns along a stroke, without an end that another stroke already lit."""
    length = sum(math.dist(a, b) for a, b in pairwise(path))
    points = _spread(path, max(2, round(length / SPACING) + 1))
    return points[0 if first else 1:len(points) if last else -1]


def _zero() -> tuple[Point, ...]:
    return _hang(_arc(0, 98, 66, 98, -90, 270), last=False)


def _one() -> tuple[Point, ...]:
    return _hang(_line((-24, 38), (22, 0)), last=False) + _hang(_line((22, 0), (22, HEIGHT)))


def _two() -> tuple[Point, ...]:
    """The approved mockup's 2: thirteen lanterns down to the corner, and four more for the foot."""
    r = HEIGHT * .36
    bowl = _arc(0, r, r, r, 196, 382)
    foot = (-r * 1.02, HEIGHT)
    neck = _curve(bowl[-1], (r * .72, HEIGHT * .60), (-r * .42, HEIGHT * .74), foot)
    base = tuple(Point(foot[0] + (r * 1.08 - foot[0]) * k / 4, HEIGHT) for k in range(1, 5))
    return _spread(bowl + neck[1:], 13) + base


def _three() -> tuple[Point, ...]:
    """Two bowls that share one lantern at the waist."""
    return _hang(_arc(-2, 46, 56, 46, 200, 400)) + (Point(12, 91),) + _hang(_arc(-2, 144, 68, 52, -50, 160))


def _four() -> tuple[Point, ...]:
    stem = _hang(_line((34, 0), (34, HEIGHT)))
    bar = stem[4].y
    return (_hang(_line((34, 0), (-70, bar)), first=False)
            + _hang(_line((-70, bar), (34, bar)), first=False, last=False) + stem + (Point(68, bar),))


def _five() -> tuple[Point, ...]:
    bowl = _arc(-4, 131, 68, 65, 221, 510)
    return (_hang(_line((56, 0), (-46, 0))) + _hang(_line((-46, 0), bowl[0]), first=False)
            + _hang(bowl, first=False))


def _six() -> tuple[Point, ...]:
    """One stroke that curls in and stops short of itself."""
    stem = _curve((46, 0), (-14, 8), (-66, 60), (-66, 132))
    return _hang(stem + _arc(0, 132, 66, 64, 180, -110)[1:])


def _seven() -> tuple[Point, ...]:
    return _hang(_line((-68, 0), (68, 0))) + _hang(_curve((68, 0), (28, 60), (-14, 120), (-22, HEIGHT)), first=False)


def _eight() -> tuple[Point, ...]:
    """Two open loops that cross at one lantern."""
    return _hang(_arc(0, 46, 54, 46, 132, 408)) + (Point(0, 91),) + _hang(_arc(0, 144, 68, 52, -56, 236))


def _nine() -> tuple[Point, ...]:
    return tuple(Point(-p.x, HEIGHT - p.y) for p in _six())


_DIGITS: tuple[Callable[[], tuple[Point, ...]], ...] = (
    _zero, _one, _two, _three, _four, _five, _six, _seven, _eight, _nine)


def digit_rows(age: int) -> tuple[tuple[Point, ...], ...]:
    """Each digit's lanterns, placed in the sky, left to right."""
    digits = tuple(_DIGITS[int(d)]() for d in str(age))
    if len(digits) == 1:
        return (tuple(Point(CENTRE + p.x, TOP + p.y) for p in digits[0]),)
    spans = tuple((min(p.x for p in d), max(p.x for p in d)) for d in digits)
    starts = tuple(accumulate((b - a + DIGIT_GAP for a, b in spans), initial=0.0))
    left = CENTRE - (starts[-1] - DIGIT_GAP) / 2
    return tuple(tuple(Point(left + start - a + p.x, TOP + p.y) for p in d)
                 for d, start, (a, _) in zip(digits, starts, spans))


def digit_slots(age: int) -> tuple[Point, ...]:
    """Every lantern's place in the number, in the order they arrive."""
    return tuple(p for row in digit_rows(age) for p in row)
