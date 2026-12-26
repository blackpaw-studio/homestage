"""Where every lantern is at a moment of the show. Pure functions of the time since it began: nothing is accumulated,
so a frame can be drawn for any moment, in any order, and hours in is as smooth as the first minute.

Lanterns drift up all the time. Every `GATHER_EVERY_S` the rest of the sky dims while a few dozen small ones rise off
the water, hang as the age for about `READABLE_S`, then let go. A lantern's light reaches much further than its paper,
so it fades (`glow`) before the lantern leaves the frame and starts again at the water.
"""

from __future__ import annotations

import math
from typing import Literal, NamedTuple

from director.card import ENCODE_FPS
from director.card.event.digits import LANTERN_H, Point
from director.card.event.ease import lerp, smooth
from director.card.event.geometry import CENTRE, HORIZON

TICK_S = 1 / ENCODE_FPS
LATE_TICKS = 1.5  # further than this from the wall clock, the show's time is put right
MAX_STEP_PX = 20.0  # no visible lantern moves further than this in one frame

GATHER_FIRST_S = 3.6
GATHER_EVERY_S = 50.0
READABLE_S = 10.0  # how long the number can be read, each time
_RISE_S = 4.3  # one lantern's way from the water to its place
_STAGGER_S = 1.4  # from the first lantern's start to the last one's, however many there are
_FORMED_S = _RISE_S + _STAGGER_S
_RELEASE_S = _FORMED_S + READABLE_S - 1.0  # it reads for half a second either side of standing complete
_GONE_S = _RELEASE_S + 7.7  # the last lantern has left the frame

SONG_FADE_S = 1.3
_SONG_OUT_S = 0.65  # the old song is gone before the new one comes: two titles never overlap

MESSAGES_FROM_S = 4.5  # the name is written by now
MESSAGE_S = 12.0  # from one message's turn to the next
MESSAGE_FADE_S = 1.5


class LanternPose(NamedTuple):
    key: str
    x: float  # of its centre
    y: float
    h: float
    on: float  # how solid it is, 0-1
    glow: float  # how much light it gives, 0-1
    turn: float  # radians
    layer: Literal["sky", "digit", "near"]


class _Drifter(NamedTuple):
    """A lantern of the ambient sky."""

    offset: float  # from the centre line
    size: float
    period: float  # seconds from the water to the top
    phase: float
    sway: float
    wake: float  # when it lights during the entrance


class _Flight(NamedTuple):
    """How one lantern of the number comes and goes."""

    start: float  # where it leaves the water, from the centre line
    bow: float  # how far its way there bends
    sway: float
    part: float  # which way it drifts once let go


class _Near(NamedTuple):
    """A lantern close to the viewer, out of focus."""

    x: float
    period: float
    phase: float
    h: float
    sway: float


# From a seeded generator, written out so the card needs none.
_DRIFTERS = tuple(_Drifter(*row) for row in (
    (357.8, 111.2, 84.97, 0.0, 0.56, 1.97), (-423.7, 98.8, 62.27, 0.618, 6.04, 2.09),
    (165.1, 115.7, 95.72, 0.236, 1.32, 2.59), (-330.6, 85.1, 65.02, 0.854, 6.01, 1.15),
    (245.7, 114.6, 74.73, 0.472, 0.0, 0.93), (-255.8, 121.8, 81.04, 0.09, 2.71, 0.73),
    (358.9, 82.7, 85.5, 0.708, 3.13, 1.75), (-226.7, 83.8, 64.45, 0.326, 4.04, 0.97),
    (104.7, 83.1, 93.01, 0.944, 4.48, 1.82), (-232.5, 125.6, 68.0, 0.562, 3.99, 0.23),
    (313.1, 136.1, 84.92, 0.18, 0.48, 1.86), (-204.5, 132.5, 58.69, 0.798, 0.07, 0.47),
    (212.0, 130.0, 79.46, 0.416, 4.17, 0.32), (-157.7, 95.9, 81.86, 0.034, 4.73, 1.81),
    (192.2, 82.2, 74.02, 0.652, 1.61, 2.33), (-394.7, 124.7, 62.6, 0.27, 4.96, 0.24),
    (144.6, 117.7, 70.25, 0.888, 5.21, 2.13), (-311.3, 110.8, 92.7, 0.506, 5.24, 0.28),
    (425.0, 99.3, 69.23, 0.124, 5.48, 2.77), (-355.0, 118.9, 58.39, 0.742, 1.74, 2.47),
    (429.5, 89.1, 86.91, 0.36, 0.71, 2.29), (-217.7, 75.3, 64.68, 0.978, 3.58, 1.52),
    (326.8, 93.7, 80.66, 0.596, 2.37, 2.35), (-102.2, 110.0, 80.33, 0.214, 0.37, 2.34),
))
_FLIGHTS = tuple(_Flight(*row) for row in (
    (88.79, 0.9, 1.18, -0.04), (240.88, 0.89, 4.32, -0.07), (160.96, -0.09, 3.37, 0.09),
    (283.82, -0.98, 4.41, 0.21), (-82.94, -0.53, 3.59, -0.23), (201.27, -0.02, 4.18, 0.14),
    (-317.06, -0.62, 2.63, 0.05), (-88.07, -0.44, 0.16, -0.04), (290.14, -0.94, 3.78, -0.15),
    (311.32, 0.61, 1.36, 0.24), (-124.63, 0.38, 1.65, -0.1), (-287.88, -0.41, 2.58, -0.24),
    (-322.25, -0.98, 5.54, -0.04), (274.89, -0.04, 3.52, -0.06), (184.92, -0.31, 5.09, -0.05),
    (-246.07, -0.17, 0.18, -0.06), (-74.61, 0.42, 6.29, -0.17), (72.14, 0.67, 4.3, -0.13),
    (-52.94, 0.87, 3.28, 0.09), (-126.25, 0.58, 3.54, 0.14), (-145.1, -0.54, 1.14, 0.05),
    (-277.84, -0.31, 4.19, -0.11), (-158.64, -0.53, 2.98, 0.13), (-155.91, 0.06, 6.24, 0.0),
    (-151.94, 0.68, 5.7, 0.12), (-115.21, 0.0, 2.03, 0.21), (-322.94, 0.75, 1.65, -0.18),
    (224.18, 0.58, 0.25, -0.1), (-267.91, 0.49, 5.7, -0.1), (-95.1, -0.93, 0.63, -0.22),
    (147.97, -0.59, 2.94, -0.11), (13.01, 0.11, 2.18, -0.12), (269.3, 0.87, 2.94, -0.05),
    (12.03, 0.08, 6.03, -0.03), (-103.35, 0.9, 4.09, -0.18), (31.05, 0.64, 3.56, -0.12),
    (-90.51, 0.46, 3.51, -0.24), (-118.11, 0.48, 0.39, -0.05), (38.38, -0.39, 4.32, -0.22),
    (287.09, 0.51, 5.52, 0.01), (-22.79, -0.38, 0.63, 0.01), (-125.5, 0.73, 1.03, -0.23),
    (190.41, 0.96, 2.72, 0.19), (144.29, 0.57, 3.71, 0.0), (85.63, 0.59, 5.99, 0.2),
    (153.88, 0.86, 0.17, -0.24), (-162.01, -0.99, 3.53, -0.15), (248.93, -0.81, 4.87, -0.22),
    (289.5, -0.27, 1.76, -0.09), (135.32, 0.73, 4.22, -0.18), (-83.22, -0.03, 1.72, 0.22),
    (136.69, 0.4, 1.56, 0.02), (-176.54, -0.36, 4.89, -0.13), (120.49, -0.52, 5.0, -0.17),
))
_NEAR = (_Near(70, 46, .42, 208, 1.0), _Near(1010, 57, .18, 236, 3.1))


def gather_at(t: float) -> tuple[float | None, float]:
    """(seconds into the current gathering or None, how far the rest of the sky has dimmed for it)."""
    age = (t - GATHER_FIRST_S) % GATHER_EVERY_S
    if t < GATHER_FIRST_S or age >= _GONE_S:
        return None, 0.0
    return age, smooth((age - 1.2) / 2.2) * (1 - smooth((age - _RELEASE_S - .7) / 2.6))


def is_travelling(t: float) -> bool:
    """Whether lanterns of the number are on their way to it or away from it."""
    age, _ = gather_at(t)
    return age is not None and not _FORMED_S <= age < _RELEASE_S


def _turn(t: float, x: float) -> float:
    return .05 * math.sin(t * .7 + x * .01)


def _drift(i: int, d: _Drifter, t: float, focus: float, half: float) -> LanternPose:
    """`half` is the number's half width: a lantern passing behind the number goes dark for it."""
    p = (d.phase + t / d.period) % 1
    x = CENTRE + d.offset * (1 + .55 * p) + math.sin(t * .35 + d.sway) * 13 * (.2 + p)
    y = HORIZON - 30 - 960 * p ** 1.55
    h = d.size * (.09 + .91 * p ** 1.35)
    behind_text = 1 - .3 * smooth((y - 500) / 60) * (1 - smooth((y - 720) / 40))
    flicker = .90 + .07 * math.sin(t * 2.3 + d.sway * 5)
    behind_number = smooth((half + 24 + h / 3 - abs(x - CENTRE)) / 24) * smooth((500 - y) / 50)
    lit = (smooth((t - d.wake) / 1.5) * smooth(p / .04) * behind_text * flicker
           * (1 - .45 * focus) * (1 - focus * behind_number))
    on, glow = lit * smooth((y + 168) / 80), lit * smooth((y + 168) / 220)
    return LanternPose(f"sky{i}", x, y, h, on, glow, _turn(t, x), "sky")


def _gathered(i: int, n: int, slot: Point, t: float, age: float) -> LanternPose | None:
    f = _FLIGHTS[i]
    a = age - i * _STAGGER_S / max(1, n - 1)
    if a <= 0:
        return None
    u = smooth(a / _RISE_S)
    settled = smooth((a - 3.4) / 1.2)
    x = lerp(CENTRE + f.start, slot.x, u) + math.sin(math.pi * u) * 70 * f.bow
    x += math.sin(t * .8 + f.sway) * 2.2 * settled
    y = lerp(HORIZON - 26, slot.y, u ** .92) + math.sin(t + f.sway * 2) * 2.6 * settled
    h = lerp(7, LANTERN_H, u ** 1.2)
    free = age - _RELEASE_S - abs(f.bow) * .9
    if free > 0:  # let go: they keep rising, faster and apart
        x += f.part * 46 * free ** 1.5
        y -= 14 * free ** 2.05
        h *= 1 + .07 * free
    lit = smooth(a / .9) * (.96 + .07 * math.sin(t * 2.6 - i * .45))
    on, glow = lit * smooth((y + 230) / 195), .62 * lit * smooth((y + 170) / 170)
    return LanternPose(f"digit{i}", x, y, h, min(1.0, on), glow, _turn(t, x), "digit")


def _close(i: int, n: _Near, t: float, focus: float) -> LanternPose:
    p = (n.phase + t / n.period) % 1
    x = n.x + math.sin(t * .3 + n.sway) * 14
    y = 1000 - 1330 * p
    # they come into view only above the name
    lit = smooth(t / 2.5) * smooth((660 - y) / 260) * (.80 - .35 * focus)
    on, glow = lit * smooth((y + 320) / 120), lit * smooth((y + 320) / 420)
    return LanternPose(f"near{i}", x, y, n.h, on, glow, _turn(t, x), "near")


def poses(t: float, slots: tuple[Point, ...]) -> tuple[LanternPose, ...]:
    """Every lantern at `t`, furthest first. `slots` is the number they gather into; empty for no number."""
    age, focus = gather_at(t) if slots else (None, 0.0)
    half = max((abs(s.x - CENTRE) for s in slots), default=0.0)
    number = () if age is None else (_gathered(i, len(slots), s, t, age) for i, s in enumerate(slots))
    return (*(_drift(i, d, t, focus, half) for i, d in enumerate(_DRIFTERS)),
            *(p for p in number if p is not None),
            *(_close(i, n, t, focus) for i, n in enumerate(_NEAR)))


def next_t(prev: float, wall: float) -> float:
    """The show time of the frame after `prev`. Even steps keep motion smooth while calls jitter; once the wall clock
    is further than LATE_TICKS away it wins, forwards at once and backwards by waiting for it."""
    if wall - prev > LATE_TICKS * TICK_S:
        return wall
    step = prev + TICK_S
    return prev if step - wall > LATE_TICKS * TICK_S else step


def song_alphas(elapsed: float) -> tuple[float, float]:
    """How solid the old and the new song are, `elapsed` seconds into the change from one to the other."""
    return 1 - smooth(elapsed / _SONG_OUT_S), smooth((elapsed - _SONG_OUT_S) / (SONG_FADE_S - _SONG_OUT_S))


def messages_at(t: float, count: int) -> tuple[tuple[int, float], ...]:
    """(which, how solid) for the message whose turn it is and the one after it, out of `count`. As with songs, the
    old one is gone before the new one comes. A lone message stays."""
    since = t - MESSAGES_FROM_S
    if count == 0 or since < 0:
        return ()
    turn, into = divmod(since, MESSAGE_S)
    arrived = smooth(since / MESSAGE_FADE_S)
    if count == 1:
        return ((0, arrived),)
    fading, half = into - (MESSAGE_S - MESSAGE_FADE_S), MESSAGE_FADE_S / 2
    now, after = int(turn) % count, int(turn + 1) % count
    return (now, min(arrived, 1 - smooth(fading / half))), (after, smooth((fading - half) / half))
