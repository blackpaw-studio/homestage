"""The briefing card's day chart: temperature as a line and chance of rain as bars, from 6 AM to 10 PM.

Points are placed by local hour, never by their index, so a missing hour or a zone that is off the clock hour still
lines up. Rain bars stand in the lower half and the line stays above them, so neither hides the other; on a dry day
the line gets the whole height. The dot is now.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from director.card.header.shapes import D, L, Prim, R
from director.card.header.tokens import BLUE
from director.card.layout import BG, TEXT

Points = Sequence[tuple[float, float]]  # (x, value), sorted by x

FIRST_HOUR, LAST_HOUR = 6, 22
BAR_MIN = 20  # %: below this an hour counts as dry
BAR_SHARE = 0.46  # of the height, for a bar at 100 %
BAR_WIDTH = 0.66  # of its hour
BAR_RADIUS = 6
WET_FLOOR = 0.52  # of the height, kept under the line when there are bars: above BAR_SHARE by more than the line
DRY_FLOOR = 22  # px kept under the line when there are none
MIN_SPAN = 1  # degree: the least temperature range the height stands for, so a flat day stays flat
BASELINE = "#3a3a40"  # a hairline; never text
BASELINE_W = 3
SAMPLES = 6  # line points per hour
SIGMA = 5  # samples of Gaussian smoothing
REACH = 3 * SIGMA
KERNEL = tuple(math.exp(-((j / SIGMA) ** 2) / 2) for j in range(-REACH, REACH + 1))


@dataclass(frozen=True)
class Plot:
    """Where a chart goes: its hours run from x0 to x1, and its baseline is `h` below `top`."""

    x0: float
    x1: float
    top: float
    h: float
    line_w: float

    @property
    def base(self) -> float:
        return self.top + self.h

    @property
    def dot(self) -> float:
        return self.line_w * 4

    @property
    def halo(self) -> float:
        return self.dot + 10

    @property
    def box(self) -> tuple[float, float, float, float]:
        """x, y, w, h of everything the chart may paint: the dot can sit on any edge of the line, which stays well above
        the baseline."""
        pad = self.halo / 2
        return self.x0 - pad, self.top - pad, self.x1 - self.x0 + 2 * pad, pad + self.h + BASELINE_W

    def hour_x(self, hour: float) -> float:
        return self.x0 + (self.x1 - self.x0) * (hour - FIRST_HOUR) / (LAST_HOUR - FIRST_HOUR)


def chart(temps: Points, rain: Sequence[tuple[float, int]], now: float | None, plot: Plot) -> list[Prim]:
    """`temps` are (local hour, temperature); `rain` is (the hour's start, chance in %); `now` is a local hour.
    Nothing at all when fewer than two temperatures fall in the charted day."""
    known = sorted(dict(temps).items())
    if sum(FIRST_HOUR <= hour <= LAST_HOUR for hour, _ in known) < 2:
        return []
    bars = _bars(rain, plot)
    line = _line(known, bool(bars), plot)
    baseline = L(((plot.x0, plot.base), (plot.x1, plot.base)), BASELINE_W, BASELINE, z=0)
    return [baseline, *bars, L(line, plot.line_w, TEXT, z=3), *_dot(line, now, plot)]


def _bars(rain: Sequence[tuple[float, int]], plot: Plot) -> list[Prim]:
    """A bar for each wet hour, centred in the part of that hour that is charted."""
    spans = [(max(hour, FIRST_HOUR), min(hour + 1, LAST_HOUR), chance) for hour, chance in rain if chance >= BAR_MIN]
    return [_bar(plot.hour_x(start), plot.hour_x(end), chance, plot) for start, end, chance in spans if start < end]


def _bar(left: float, right: float, chance: int, plot: Plot) -> R:
    w, h = (right - left) * BAR_WIDTH, plot.h * BAR_SHARE * chance / 100
    return R((left + right - w) / 2, plot.base - h, w, h, min(BAR_RADIUS, w / 3), BLUE, z=1)


def _line(known: Points, wet: bool, plot: Plot) -> tuple[tuple[float, float], ...]:
    """The temperatures as a smooth line: a Gaussian over the straight lines between the known hours."""
    start, end = max(FIRST_HOUR, known[0][0]), min(LAST_HOUR, known[-1][0])
    steps = max(1, round((end - start) * SAMPLES))
    hours = [start + (end - start) * i / steps for i in range(steps + 1)]
    raw = [_value_at(known, hour) for hour in hours]
    low, high = min(raw), max(raw)
    floor = plot.base - (plot.h * WET_FLOOR if wet else DRY_FLOOR)
    per_degree = (floor - plot.top - plot.line_w) / max(MIN_SPAN, high - low)
    return tuple((plot.hour_x(hour), floor - (value - low) * per_degree)
                 for hour, value in zip(hours, _smooth(raw), strict=True))


def _smooth(values: Sequence[float]) -> list[float]:
    last = len(values) - 1
    return [sum(k * values[max(0, min(last, i + j))] for j, k in enumerate(KERNEL, -REACH)) / sum(KERNEL)
            for i in range(len(values))]


def _value_at(points: Points, x: float) -> float:
    """The value at `x` on the straight lines through `points`, which must reach both sides of it."""
    i = max(1, min(len(points) - 1, bisect_right(points, x, key=lambda p: p[0])))
    (xa, a), (xb, b) = points[i - 1], points[i]
    return a + (b - a) * (x - xa) / (xb - xa)


def _dot(line: Points, now: float | None, plot: Plot) -> list[Prim]:
    if now is None or not line[0][0] <= plot.hour_x(now) <= line[-1][0]:
        return []
    x = plot.hour_x(now)
    y = _value_at(line, x)
    return [D(x, y, plot.halo, BG, z=4), D(x, y, plot.dot, TEXT, z=5)]
