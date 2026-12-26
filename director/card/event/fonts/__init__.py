"""The bundled DM Serif Display faces (SIL OFL 1.1, see OFL.txt), loaded with Pillow's basic layout.

As in `director.card.fonts`: the basic layout keeps rasterization the same on every machine, and each thread keeps its
own font objects because a FreeTypeFont is not safe to use from two threads at once.
"""

from __future__ import annotations

import threading
from functools import lru_cache
from importlib import resources
from io import BytesIO

from PIL import ImageFont

REGULAR, ITALIC = "DMSerifDisplay-Regular.ttf", "DMSerifDisplay-Italic.ttf"
FONTS_PER_THREAD = 64
_local = threading.local()


@lru_cache(maxsize=None)
def _font_bytes(face: str) -> bytes:
    return resources.files(__name__).joinpath(face).read_bytes()


def load_serif(face: str, px: int) -> ImageFont.FreeTypeFont:
    """REGULAR or ITALIC at a whole pixel size, cached per thread."""
    fonts = getattr(_local, "fonts", None)
    if fonts is None or len(fonts) >= FONTS_PER_THREAD:
        fonts = _local.fonts = {}
    if (face, px) not in fonts:
        fonts[face, px] = ImageFont.truetype(BytesIO(_font_bytes(face)), px, layout_engine=ImageFont.Layout.BASIC)
    return fonts[face, px]
