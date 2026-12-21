"""Symbol-like glyphs for the island, drawn in-house in the style of SF Symbols (no Apple assets).

Each glyph is built in a unit box (0–1 on both axes, y down) and placed by its centre and size, so it sits on the
island's end-cap centre. Strokes use the weight of the text beside them (Inter SemiBold's stem is ~0.12 em).
"""

from __future__ import annotations

from collections.abc import Callable

from director.card.header.shapes import D, L, P, Prim, R

Pt = tuple[float, float]
Symbol = Callable[[float, float, float, str], list[Prim]]  # (cx, cy, size, accent) -> prims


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


def bell(cx: float, cy: float, s: float, colour: str, z: int = 3) -> list[Prim]:
    """bell.fill-like: a flared dome on a lip, with its clapper below."""
    at = _placer(cx, cy, s)
    left = _bezier(at(0.5, 0.06), at(0.30, 0.06), at(0.24, 0.32), at(0.20, 0.55))
    right = _bezier(at(0.80, 0.55), at(0.76, 0.32), at(0.70, 0.06), at(0.5, 0.06))
    dome = (*left, at(0.10, 0.72), at(0.90, 0.72), *right)
    x, y = at(0.5, 0.88)
    return [P(dome, colour, z=z), L((at(0.10, 0.72), at(0.90, 0.72)), 0.1 * s, colour, z=z),
            D(x, y, 0.17 * s, colour, z=z)]


def warning_triangle(cx: float, cy: float, s: float, colour: str, cut: str, z: int = 3) -> list[Prim]:
    """exclamationmark.triangle.fill-like: a rounded filled triangle with the exclamation cut through in `cut`."""
    at = _placer(cx, cy, s)
    r = 0.05  # corner rounding, as a round-joined stroke round the shrunk outline
    apex, left, right = (0.5, 0.08), (0.04, 0.90), (0.96, 0.90)
    centre = ((apex[0] + left[0] + right[0]) / 3, (apex[1] + left[1] + right[1]) / 3)
    inradius = 0.2694  # of this triangle: edges move in by `r` when its corners shrink by 1 - r / inradius
    k = 1 - r / inradius
    outline = tuple(at(centre[0] + (u - centre[0]) * k, centre[1] + (v - centre[1]) * k)
                    for u, v in (apex, right, left))
    bar = (at(0.5, 0.38), at(0.5, 0.62))
    x, y = at(0.5, 0.775)
    return [P(outline, colour, z=z), L((*outline, outline[0]), 2 * r * s, colour, z=z),
            L(bar, 0.09 * s, cut, z=z + 1), D(x, y, 0.105 * s, cut, z=z + 1)]


def _shield(at: Callable[[float, float], Pt]) -> tuple[Pt, ...]:
    top = [at(0.10, 0.10), at(0.5, 0.04), at(0.90, 0.10)]
    right = _bezier(at(0.90, 0.10), at(0.92, 0.55), at(0.80, 0.80), at(0.5, 0.97))
    left = _bezier(at(0.5, 0.97), at(0.20, 0.80), at(0.08, 0.55), at(0.10, 0.10))
    return tuple(top + right[1:] + left[1:])


def calendar_glyph(cx: float, cy: float, s: float, colour: str, cut: str, z: int = 3) -> list[Prim]:
    """A calendar page: a filled body with its header band, a cut-out date field and five date dots, and two binding
    tabs above. The field is cut in the island's black."""
    w, h = s * 0.86, s * 0.80
    x0, y0 = cx - w / 2, cy - h / 2 + s * 0.04
    r, t = s * 0.16, s * 0.085
    prims: list[Prim] = [R(x0, y0, w, h, r, colour, z=z),
                         R(x0 + t, y0 + s * 0.28, w - 2 * t, h - s * 0.28 - t, r * 0.55, cut, z=z + 1)]
    for kx in (0.30, 0.70):  # binding tabs
        prims.append(R(x0 + w * kx - s * 0.055, y0 - s * 0.10, s * 0.11, s * 0.20, s * 0.055, colour, z=z + 2))
    for i, j in ((0, 0), (1, 0), (2, 0), (0, 1), (1, 1)):  # date dots
        prims.append(D(x0 + w * (0.27 + 0.23 * i), y0 + s * (0.46 + 0.20 * j), s * 0.11, colour, z=z + 2))
    return prims


def crest(cx: float, cy: float, s: float, colour: str, ink: str = "#ffffff", z: int = 3) -> list[Prim]:
    """A team's mark when its logo isn't available: a shield in the team's colour with a white peak. It spans
    0.08–0.92 of its box wide, so a box `s / 0.84` wide puts its ink exactly `s` wide."""
    at = _placer(cx, cy, s)
    peak = P((at(0.18, 0.70), at(0.44, 0.28), at(0.58, 0.48), at(0.66, 0.40), at(0.84, 0.70)), ink, z=z + 1)
    return [P(_shield(at), colour, z=z), peak]


# The text template's symbols by name (and the alert template's warning, and the calendar template's page). `accent` is the activity's colour; the garage's doorway is cut in the island's
# black, and the rain symbol is palette-rendered (cloud in label, drops in the rain hue).
def symbol_prims(name: str, cx: float, cy: float, s: float, accent: str, island: str, label: str,
                 rain_hue: str) -> list[Prim]:
    if name == "garage":
        return garage(cx, cy, s, accent, island)
    if name == "cloud_rain":
        return cloud_rain(cx, cy, s, label, rain_hue)
    if name == "warning":
        return warning_triangle(cx, cy, s, accent, island)
    if name == "calendar":
        return calendar_glyph(cx, cy, s, accent, island)
    return bell(cx, cy, s, accent)
