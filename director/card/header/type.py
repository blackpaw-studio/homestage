"""Header typography: measuring, ellipsis, and the numerals Pillow's basic layout can't set on its own.

Inter has `tnum` and a cap-height colon, but the basic layout engine (deterministic rasterizing) applies no OpenType
features. So a time or score is laid out here, one glyph at a time: each digit centred in a cell as wide as the widest
digit, and colons lifted from x-height centre to cap centre.
"""

from __future__ import annotations

from dataclasses import dataclass

from director.card.fonts import load_font

CAP = 0.727  # Inter's cap height per px
COLON_RAISE = 0.118  # em: what `case` does for the colon in SF and Inter
DIGITS = "0123456789"


@dataclass(frozen=True)
class Glyph:
    """One character, centred on `x` and set on `base`."""

    x: float
    base: float
    px: float
    weight: int
    char: str


def measure(s: str, px: float, weight: int) -> float:
    return load_font(weight, round(px)).getlength(s)


def cap(px: float) -> float:
    return px * CAP


def ellipsize(s: str, px: float, weight: int, width: float) -> str:
    if measure(s, px, weight) <= width:
        return s
    while s and measure(s + "…", px, weight) > width:
        s = s[:-1]
    return s.rstrip() + "…"


def figure_w(px: float, weight: int) -> float:
    """The widest digit's advance: the width of every digit cell."""
    return max(measure(c, px, weight) for c in DIGITS)


def _advance(c: str, px: float, weight: int, tabular: bool) -> float:
    return figure_w(px, weight) if tabular and c in DIGITS else measure(c, px, weight)


def numeric_w(s: str, px: float, weight: int, tabular: bool = True) -> float:
    return sum(_advance(c, px, weight, tabular) for c in s)


def numeric(x: float, base: float, px: float, weight: int, s: str, anchor: str = "l",
            tabular: bool = True) -> tuple[Glyph, ...]:
    """A time or a score as per-character glyphs. `anchor` is l, m or r, on the run's width."""
    start = x - {"l": 0.0, "m": numeric_w(s, px, weight, tabular) / 2, "r": numeric_w(s, px, weight, tabular)}[anchor]
    out: list[Glyph] = []
    for c in s:
        adv = _advance(c, px, weight, tabular)
        out.append(Glyph(start + adv / 2, base - (px * COLON_RAISE if c == ":" else 0.0), px, weight, c))
        start += adv
    return tuple(out)
