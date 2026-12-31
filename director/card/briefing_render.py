"""Paints the briefing card: the background, then the layout's text and pictures, in the 1088 px frame.

Each picture is painted in its own cropped layer at 4×: thin curves need the finer sampling, and a full frame of it
would cost far more. The last pictures are kept, since most are icons that stand unchanged from minute to minute, and
so is the last frame, for a card whose content hasn't changed.
"""

from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image

from director.card.briefing_layout import Art, layout_briefing
from director.card.briefing_state import BriefingContent
from director.card.header.shapes import Prim, paint
from director.card.header.tokens import FRAME
from director.card.layout import BG, Text, js_round
from director.card.render import RenderResult, _rgb, measure, paint_op

ART_SAMPLING = 4
KEPT_PICTURES = 16  # a frame has at most seven


class BriefingRenderer:
    def __init__(self, size: int) -> None:
        self._size = size
        self._k = size / FRAME
        self._picture = lru_cache(maxsize=KEPT_PICTURES)(self._paint_picture)
        self._last: RenderResult | None = None

    def render(self, content: BriefingContent) -> RenderResult:
        last = self._last
        if last is not None and last.content == content:
            return last
        frame = Image.new("RGB", (self._size, self._size), _rgb(BG))
        ops = layout_briefing(content, measure)
        for art in (op for op in ops if isinstance(op, Art)):
            frame.paste(self._picture(art.w, art.h, art.prims), (js_round(art.x * self._k), js_round(art.y * self._k)))
        for text in (op for op in ops if isinstance(op, Text)):
            paint_op(frame, text, self._k)
        self._last = RenderResult(frame, content, ())
        return self._last

    def _paint_picture(self, w: float, h: float, prims: tuple[Prim, ...]) -> Image.Image:
        layer = Image.new("RGBA", (math.ceil(w * self._k), math.ceil(h * self._k)), (*_rgb(BG), 255))
        paint(layer, prims, self._k, ss=ART_SAMPLING)
        return layer.convert("RGB")
