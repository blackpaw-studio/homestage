"""Drawing primitives shared by the live-activity mockups. Not production code.

Shapes and text are drawn at SS× into L masks, grouped by colour, downsampled with Lanczos and composited at 1×.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT / "tests"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from director.card.fonts import load_font  # noqa: E402
from director.card.header.tokens import CLOCK_HALO  # noqa: E402
from director.card.render import _rgb  # noqa: E402

FRAME, MARGIN, SS = 1088, 64, 2
MEDIUM, SEMIBOLD, BOLD = 500, 600, 700
CAP = 0.727  # Inter's cap height per px
HALO_BLUR, HALO_ALPHA = CLOCK_HALO  # the NP clock's halo (14, 0.9)
DIGITS = "0123456789"
COLON_RAISE = 0.118  # em: lifts Inter's colon from x-height centre to cap centre (what `case` does in SF and Inter)


@dataclass(frozen=True)
class T:  # text
    x: float
    base: float
    px: float
    weight: int
    color: str
    s: str
    anchor: str = "ls"
    alpha: float = 1.0
    z: int = 1


@dataclass(frozen=True)
class R:  # rounded rect
    x: float
    y: float
    w: float
    h: float
    r: float
    color: str
    alpha: float = 1.0
    z: int = 0


@dataclass(frozen=True)
class D:  # disc
    cx: float
    cy: float
    d: float
    color: str
    alpha: float = 1.0
    z: int = 0


@dataclass(frozen=True)
class P:  # polygon
    pts: tuple[tuple[float, float], ...]
    color: str
    alpha: float = 1.0
    z: int = 2


@dataclass(frozen=True)
class L:  # polyline with round joins and caps
    pts: tuple[tuple[float, float], ...]
    width: float
    color: str
    alpha: float = 1.0
    z: int = 2


Prim = T | R | D | P | L


def measure(s: str, px: float, weight: int) -> float:
    return load_font(weight, round(px)).getlength(s)


def cap(px: float) -> float:
    return px * CAP


def ellipsize(s: str, px: float, weight: int, w: float) -> str:
    if measure(s, px, weight) <= w:
        return s
    while s and measure(s + "…", px, weight) > w:
        s = s[:-1]
    return s.rstrip() + "…"


# ---- numerals: tabular figures and the cap-centred colon, which Pillow's basic layout can't apply -------

def figure_w(px: float, weight: int) -> float:
    return max(measure(c, px, weight) for c in DIGITS)


def numeric_w(s: str, px: float, weight: int, tabular: bool = True) -> float:
    cell = figure_w(px, weight)
    return sum(cell if tabular and c in DIGITS else measure(c, px, weight) for c in s)


def numeric(x: float, base: float, px: float, weight: int, color: str, s: str, anchor: str = "l",
            tabular: bool = True, alpha: float = 1.0, z: int = 1) -> list[Prim]:
    """A time or score: each digit centred in a fixed cell (tnum) and colons lifted to the cap centre.
    anchor is l, m or r on the run's width."""
    w = numeric_w(s, px, weight, tabular)
    cx = x - {"l": 0, "m": w / 2, "r": w}[anchor]
    cell = figure_w(px, weight)
    out: list[Prim] = []
    for c in s:
        adv = cell if tabular and c in DIGITS else measure(c, px, weight)
        lift = px * COLON_RAISE if c == ":" else 0
        out.append(T(cx + adv / 2, base - lift, px, weight, color, c, "ms", alpha, z))
        cx += adv
    return out


# ---- painting ------------------------------------------------------------------------------------------

def _draw(draw: ImageDraw.ImageDraw, p: Prim) -> None:
    k = SS
    if isinstance(p, T):
        draw.text((p.x * k, p.base * k), p.s, font=load_font(p.weight, round(p.px * k)), fill=255, anchor=p.anchor)
    elif isinstance(p, R):
        draw.rounded_rectangle((p.x * k, p.y * k, (p.x + p.w) * k - 1, (p.y + p.h) * k - 1), radius=p.r * k, fill=255)
    elif isinstance(p, D):
        r = p.d * k / 2
        draw.ellipse((p.cx * k - r, p.cy * k - r, p.cx * k + r, p.cy * k + r), fill=255)
    elif isinstance(p, L):
        pts = [(x * k, y * k) for x, y in p.pts]
        w = round(p.width * k)
        draw.line(pts, fill=255, width=w, joint="curve")
        for x, y in (pts[0], pts[-1]):
            draw.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=255)
    else:
        draw.polygon([(x * k, y * k) for x, y in p.pts], fill=255)


def mask(prims: Iterable[Prim]) -> Image.Image:
    big = Image.new("L", (FRAME * SS, FRAME * SS), 0)
    draw = ImageDraw.Draw(big)
    for p in prims:
        _draw(draw, p)
    return big.resize((FRAME, FRAME), Image.LANCZOS)


def over(base: Image.Image, color: str | tuple[int, int, int] | Image.Image, m: Image.Image,
         alpha: float = 1.0) -> Image.Image:
    """Composite a colour (or a same-size image) onto base through mask m."""
    if alpha < 1:
        m = m.point(lambda v: round(v * alpha))
    top = color if isinstance(color, Image.Image) else Image.new("RGB", base.size, _rgb(color) if isinstance(color, str)
                                                                  else color)
    return Image.composite(top, base, m)


def paint(base: Image.Image, prims: Sequence[Prim]) -> Image.Image:
    groups: dict[tuple[int, str, float], list[Prim]] = {}
    for p in prims:
        groups.setdefault((p.z, p.color, p.alpha), []).append(p)
    for (_, color, alpha), ps in sorted(groups.items(), key=lambda kv: kv[0][0]):
        base = over(base, color, mask(ps), alpha)
    return base


def halo(base: Image.Image, prims: Sequence[Prim]) -> Image.Image:
    """The NP clock's halo: a soft dark copy of the glyphs under them."""
    if not prims:
        return base
    return over(base, (0, 0, 0), mask(prims).filter(ImageFilter.GaussianBlur(HALO_BLUR)), HALO_ALPHA)
