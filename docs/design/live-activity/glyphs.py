"""Symbol-like glyphs drawn for the mockups (no Apple assets). Not production code.

Each glyph is built in a unit box (0–1 on both axes, y down) and placed by its centre and height, so it
can sit on the island's end-cap centre the way a Dynamic Island leading symbol does. Strokes use the
weight of the text beside them (Inter Display SemiBold's stem is ~0.12 em).
"""

from __future__ import annotations

import math
from collections.abc import Callable

from prims import D, L, P, Prim, R

Pt = tuple[float, float]


def _placer(cx: float, cy: float, s: float) -> Callable[[float, float], Pt]:
    return lambda u, v: (cx + (u - 0.5) * s, cy + (v - 0.5) * s)


def _bezier(p0: Pt, p1: Pt, p2: Pt, p3: Pt, n: int = 24) -> list[Pt]:
    out = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return out


def cloud_rain(cx: float, cy: float, s: float, cloud: str, drops: str, z: int = 3) -> list[Prim]:
    """cloud.rain.fill-like, palette rendering: the cloud in label colour, the drops in the rain hue."""
    at = _placer(cx, cy, s)

    def disc(u: float, v: float, r: float) -> D:
        x, y = at(u, v)
        return D(x, y, 2 * r * s, cloud, z=z)

    x0, y0 = at(0.08, 0.30)
    body = [disc(0.58, 0.30, 0.24), disc(0.30, 0.42, 0.17), disc(0.80, 0.46, 0.13),
            R(x0, y0 + 0.12 * s, 0.84 * s, 0.30 * s, 0.15 * s, cloud, z=z)]
    stroke = 0.095 * s
    rain = [L((at(u, 0.76), at(u - 0.07, 0.96)), stroke, drops, z=z) for u in (0.30, 0.53, 0.76)]
    return body + rain


def garage(cx: float, cy: float, s: float, colour: str, cut: str, z: int = 3) -> list[Prim]:
    """A garage with its door half up: a filled house with the doorway cut through to the ground, the raised door
    showing as full-width panels across the top of the opening."""
    at = _placer(cx, cy, s)
    r = 0.06  # corner rounding, as a round-joined stroke round the shrunk outline
    house = (at(0.5, 0.04 + r), at(0.04 + r, 0.40), at(0.04 + r, 0.96 - r), at(0.96 - r, 0.96 - r),
             at(0.96 - r, 0.40))
    ox, oy = at(0.20, 0.47)
    ow, seam = 0.60 * s, 0.05 * s
    panels = (0.11 * s, 0.11 * s)
    out: list[Prim] = [P(house, colour, z=z), L((*house, house[0]), 2 * r * s, colour, z=z),
                       R(ox, oy, ow, 0.6 * s, 0.02 * s, cut, z=z + 1)]  # the doorway, past the ground line
    y = oy + seam
    for h in panels:
        out.append(R(ox, y, ow, h, 0, colour, z=z + 2))
        y += h + seam
    return out


# ---- team marks: synthetic crests standing in for Team Tracker's logo images ------------------------------

def _shield(at: Callable[[float, float], Pt]) -> tuple[Pt, ...]:
    top = [at(0.10, 0.10), at(0.5, 0.04), at(0.90, 0.10)]
    right = _bezier(at(0.90, 0.10), at(0.92, 0.55), at(0.80, 0.80), at(0.5, 0.97))
    left = _bezier(at(0.5, 0.97), at(0.20, 0.80), at(0.08, 0.55), at(0.10, 0.10))
    return tuple(top + right[1:] + left[1:])


def _waves(at: Callable[[float, float], Pt], s: float, colour: str, z: int) -> list[Prim]:
    def wave(v: float) -> L:
        pts = tuple(at(0.24 + 0.52 * i / 24, v + 0.055 * math.sin(i / 24 * 2 * math.pi)) for i in range(25))
        return L(pts, 0.085 * s, colour, z=z)
    return [wave(0.38), wave(0.58)]


def _peak(at: Callable[[float, float], Pt], colour: str, z: int) -> list[Prim]:
    return [P((at(0.18, 0.70), at(0.44, 0.28), at(0.58, 0.48), at(0.66, 0.40), at(0.84, 0.70)), colour, z=z)]


def crest(cx: float, cy: float, s: float, abbr: str, colour: str, ink: str = "#ffffff", z: int = 3) -> list[Prim]:
    """A shield in the team colour with a white device. HAR gets waves, anything else a peak."""
    at = _placer(cx, cy, s)
    device = _waves(at, s, ink, z + 1) if abbr == "HAR" else _peak(at, ink, z + 1)
    return [P(_shield(at), colour, z=z), *device]
