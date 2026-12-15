"""The bundled Inter Display faces (SIL OFL 1.1, see OFL.txt), loaded with Pillow's basic layout.

The basic layout (no raqm) keeps rasterization deterministic and matches the mockups, which
turn kerning, ligatures and contextual alternates off.

A FreeTypeFont is not safe to use from two threads at once, and cards render on a thread pool, so each thread keeps
its own font objects. The font file bytes are shared.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from importlib import resources

from PIL import ImageFont

MEDIUM, SEMIBOLD, BOLD = 500, 600, 700
FONT_FILES = {
    MEDIUM: "InterDisplay-Medium.ttf",
    SEMIBOLD: "InterDisplay-SemiBold.ttf",
    BOLD: "InterDisplay-Bold.ttf",
}


@lru_cache(maxsize=None)
def _font_bytes(weight: int) -> bytes:
    return resources.files(__name__).joinpath(FONT_FILES[weight]).read_bytes()


FONTS_PER_THREAD = 256
_local = threading.local()


def _thread_fonts() -> OrderedDict[tuple[int, int], ImageFont.FreeTypeFont]:
    fonts = getattr(_local, "fonts", None)
    if fonts is None:
        fonts = _local.fonts = OrderedDict()
    return fonts


def load_font(weight: int, px: int) -> ImageFont.FreeTypeFont:
    """The face for a CSS weight (500, 600, 700) at a whole pixel size, cached per thread (LRU)."""
    fonts, key = _thread_fonts(), (weight, px)
    font = fonts.get(key)
    if font is not None:
        fonts.move_to_end(key)
        return font
    font = ImageFont.truetype(BytesIO(_font_bytes(weight)), px, layout_engine=ImageFont.Layout.BASIC)
    fonts[key] = font
    if len(fonts) > FONTS_PER_THREAD:
        fonts.popitem(last=False)
    return font
