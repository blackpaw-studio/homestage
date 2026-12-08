"""The bundled Inter Display faces (SIL OFL 1.1, see OFL.txt), loaded with Pillow's basic layout.

The basic layout (no raqm) keeps rasterization deterministic and matches the mockups, which
turn kerning, ligatures and contextual alternates off.
"""

from __future__ import annotations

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


@lru_cache(maxsize=256)
def load_font(weight: int, px: int) -> ImageFont.FreeTypeFont:
    """The face for a CSS weight (500, 600, 700) at a whole pixel size."""
    return ImageFont.truetype(BytesIO(_font_bytes(weight)), px, layout_engine=ImageFont.Layout.BASIC)
