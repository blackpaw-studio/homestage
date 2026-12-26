"""Setting the event card's words: which face can draw them, and the largest size that fits.

DM Serif Display covers Latin only. A string it cannot draw is set whole in Inter Display, so one line never mixes
faces. Characters neither face has (emoji, CJK) are dropped rather than shown as boxes, and so is a symbol the serif
lacks: one heart does not change the whole line's face.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from PIL import ImageFont

from director.card.event.fonts import ITALIC, REGULAR, load_serif
from director.card.fonts import BOLD, MEDIUM, SEMIBOLD, load_font

Font = ImageFont.FreeTypeFont
NAME_MAX_PX, NAME_MIN_PX = 284, 44
ELLIPSIS = "…"
_MISSING = "\uffff"  # never a character, so every face draws its "no such glyph" box for it
_PROBE_PX = 48
_MEASURE_PX = 200
_SYMBOLS = frozenset({"So", "Sk", "Sm"})
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]")


@dataclass(frozen=True)
class Style:
    """A kind of line: its serif face, the Inter weight that stands in for it, and its sizes, largest first."""

    serif: str
    stand_in: int
    sizes: tuple[int, ...] = ()


NAME = Style(REGULAR, BOLD)
GREETING = Style(ITALIC, SEMIBOLD, (88,))
SONG_TITLE = Style(REGULAR, SEMIBOLD, (78, 70, 62, 56))
SONG_ARTIST = Style(ITALIC, MEDIUM, (56, 52, 48))
FINE_PRINT = Style(ITALIC, MEDIUM, tuple(range(29, 21, -1)))


@dataclass(frozen=True)
class Fitted:
    text: str
    font: Font


def _loader(style: Style, serif: bool) -> Callable[[int], Font]:
    return (lambda px: load_serif(style.serif, px)) if serif else (lambda px: load_font(style.stand_in, px))


@lru_cache(maxsize=4096)
def _drawable(char: str, serif: bool) -> bool:
    if char == " ":
        return True
    if not char.isprintable():
        return False
    font = _loader(NAME, serif)(_PROBE_PX)
    glyph, missing = font.getmask(char), font.getmask(_MISSING)
    return (glyph.size, bytes(glyph)) != (missing.size, bytes(missing))


def _kept(char: str) -> bool:
    return _drawable(char, True) or (unicodedata.category(char) not in _SYMBOLS and _drawable(char, False))


def plain(raw: str) -> str:
    """`raw` on one line, without the characters that cannot be drawn."""
    composed = unicodedata.normalize("NFC", " ".join(raw.split()))
    kept = "".join(c for c in composed if _kept(c))
    return " ".join(_EMPTY_BRACKETS.sub("", kept).split())


def _face(text: str, style: Style) -> Callable[[int], Font]:
    return _loader(style, all(_drawable(c, True) for c in text))


def _cut(text: str, font: Font, width: float) -> str:
    """`text` with an ellipsis, as much of it as fits."""
    def length(n: int) -> float:
        return font.getlength(text[:n].rstrip() + ELLIPSIS)

    return text[:bisect_right(range(1, len(text) + 1), width, key=length)].rstrip() + ELLIPSIS


def fit_line(text: str, style: Style, width: float) -> Fitted:
    """The largest of the style's sizes that fits `width`; at the smallest, cut to fit."""
    face = _face(text, style)
    for px in style.sizes:
        if face(px).getlength(text) <= width:
            return Fitted(text, face(px))
    smallest = face(style.sizes[-1])
    return Fitted(_cut(text, smallest, width), smallest)


def fit_name(text: str, width: float) -> Fitted:
    """The name as large as its width allows, and no taller than plain letters at the largest size."""
    face = _face(text, NAME)
    x0, top, x1, _ = face(_MEASURE_PX).getbbox(text, anchor="ls")
    tallest = -face(_MEASURE_PX).getbbox("l", anchor="ls")[1]
    by_width = int(width * _MEASURE_PX / max(1.0, x1 - x0, face(_MEASURE_PX).getlength(text)))
    by_height = int(NAME_MAX_PX * tallest / max(tallest, -top))
    px = max(NAME_MIN_PX, min(NAME_MAX_PX, by_width, by_height))
    font = face(px)
    return Fitted(text if font.getlength(text) <= width else _cut(text, font, width), font)
