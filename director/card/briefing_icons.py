"""The briefing card's weather icons and its sunrise and sunset marks, drawn in-house (no third-party assets).

One set: white shapes with blue for water, built in a unit box (0–1 on both axes, y down) like the island's glyphs.
Where one shape overlaps another, the gap between them is painted in the card's background, so the icons only suit
that background. They are made for `paint` at 4×, because small rays show steps at the header's sampling.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from types import MappingProxyType

from director.card.header.glyphs import cloud_rain
from director.card.header.shapes import D, L, P, Prim, R
from director.card.header.tokens import BLUE
from director.card.layout import BG, TEXT, TEXT2

Pt = tuple[float, float]
Box = tuple[float, float, float, float]  # x, y, w, h

BLEED = 0.08  # the share of an icon's size that a ray or a bolt's tip may reach past its nominal square
STROKE = 0.085
RAY_STEP = 45  # degrees


def _at(cx: float, cy: float, s: float, u: float, v: float) -> Pt:
    return cx + (u - 0.5) * s, cy + (v - 0.5) * s


def _on_circle(x: float, y: float, r: float, degrees: float) -> Pt:
    return x + math.cos(math.radians(degrees)) * r, y + math.sin(math.radians(degrees)) * r


def _half_disc(x: float, y: float, r: float, color: str) -> P:
    """The upper half of a disc, flat side down."""
    return P(tuple(_on_circle(x, y, r, a) for a in range(180, 361, 6)), color)


def _cloud(cx: float, cy: float, s: float, color: str = TEXT, grow: float = 0.0, z: int = 3) -> list[Prim]:
    """`cloud_rain`'s cloud, centred on its own; `grow` fattens it, for the gap round an overlap."""
    def disc(u: float, v: float, r: float) -> D:
        return D(*_at(cx, cy, s, u, v), 2 * (r * s + grow), color, z=z)

    x, y = _at(cx, cy, s, 0.08, 0.56)
    return [disc(0.58, 0.44, 0.24), disc(0.30, 0.56, 0.17), disc(0.80, 0.60, 0.13),
            R(x - grow, y - grow, 0.85 * s + 2 * grow, 0.17 * s + 2 * grow, 0.085 * s + grow, color, z=z)]


def _sun(cx: float, cy: float, s: float, z: int = 3) -> list[Prim]:
    rays = [L((_on_circle(cx, cy, 0.33 * s, a), _on_circle(cx, cy, 0.45 * s, a)), STROKE * s, TEXT, z=z)
            for a in range(0, 360, RAY_STEP)]
    return [D(cx, cy, 0.42 * s, TEXT, z=z), *rays]


def _moon(cx: float, cy: float, s: float) -> list[Prim]:
    return [D(*_at(cx, cy, s, 0.48, 0.5), 0.78 * s, TEXT, z=2), D(*_at(cx, cy, s, 0.66, 0.38), 0.66 * s, BG, z=3)]


def _partly(cx: float, cy: float, s: float) -> list[Prim]:
    sun, cloud = _at(cx, cy, s, 0.66, 0.34), _at(cx, cy, s, 0.44, 0.60)
    return [*_sun(*sun, 0.82 * s, z=1), *_cloud(*cloud, 0.84 * s, BG, grow=0.06 * s, z=2), *_cloud(*cloud, 0.84 * s)]


def _fog(cx: float, cy: float, s: float) -> list[Prim]:
    bars = [L((_at(cx, cy, s, u0, v), _at(cx, cy, s, u1, v)), STROKE * s, TEXT, z=3)
            for u0, u1, v in ((0.10, 0.90, 0.70), (0.24, 0.76, 0.88))]
    return [*_cloud(cx, cy - 0.22 * s, 0.8 * s), *bars]


def _rain(cx: float, cy: float, s: float) -> list[Prim]:
    return cloud_rain(cx, cy, s, TEXT, BLUE)


def _raised_cloud(cx: float, cy: float, s: float) -> list[Prim]:
    """The rain icon without its drops, which leaves the same room below the cloud."""
    return [p for p in _rain(cx, cy, s) if not isinstance(p, L)]


def _storm(cx: float, cy: float, s: float) -> list[Prim]:
    bolt = tuple(_at(cx, cy, s, u, v) for u, v in (
        (0.58, 0.44), (0.32, 0.78), (0.48, 0.78), (0.40, 1.04), (0.70, 0.66), (0.54, 0.66), (0.66, 0.44)))
    return [*_raised_cloud(cx, cy, s), L((*bolt, bolt[0]), 0.13 * s, BG, z=4), P(bolt, TEXT, z=5)]


def _snow(cx: float, cy: float, s: float) -> list[Prim]:
    flakes = [D(*_at(cx, cy, s, u, v), 0.12 * s, BLUE, z=4) for u, v in ((0.26, 0.82), (0.5, 0.92), (0.74, 0.82))]
    return [*_raised_cloud(cx, cy, s), *flakes]


ICONS: MappingProxyType[str, Callable[[float, float, float], list[Prim]]] = MappingProxyType({
    "sun": _sun, "moon": _moon, "partly": _partly, "cloud": _cloud,
    "fog": _fog, "rain": _rain, "storm": _storm, "snow": _snow,
})


def icon(name: str, cx: float, cy: float, s: float) -> list[Prim]:
    """The named icon, centred on (cx, cy) at size `s`. An unknown name raises KeyError."""
    return ICONS[name](cx, cy, s)


def icon_box(cx: float, cy: float, s: float) -> Box:
    """Everything an icon may paint: its square plus the bleed."""
    side = s * (1 + 2 * BLEED)
    return cx - side / 2, cy - side / 2, side, side


def sun_mark(cx: float, base: float, s: float, rising: bool) -> list[Prim]:
    """A half sun on the horizon with an arrow above it: up for sunrise, down for sunset."""
    y = base - 0.02 * s
    tip, tail = (y - 0.86 * s, y - 0.56 * s) if rising else (y - 0.56 * s, y - 0.86 * s)
    wing = tip + (0.13 if rising else -0.13) * s
    w = STROKE * s
    return [_half_disc(cx, y - 0.16 * s, 0.24 * s, TEXT2),
            L(((cx - 0.44 * s, y), (cx + 0.44 * s, y)), w, TEXT2),
            L(((cx, tail), (cx, tip)), w, TEXT2),
            L(((cx - 0.13 * s, wing), (cx, tip), (cx + 0.13 * s, wing)), w, TEXT2)]


def sun_mark_box(cx: float, base: float, s: float) -> Box:
    """Everything a mark may paint: the horizon's stroke reaches a little below `base`."""
    return cx - s / 2, base - 0.95 * s, s, s
