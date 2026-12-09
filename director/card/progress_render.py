"""Paints the progress card: background, the icon's glow, the monogram icon, then the layout's ops.

Everything is in the 1088 px frame, scaled by size / 1088 and rounded once at paint time. The
icon is always the title's monogram, so a card keeps one colour (and one glow) for its title.
"""

from __future__ import annotations

from PIL import Image

from director.card.layout import BG
from director.card.np_icon import glow_color, monogram, paint_glow, paint_icon
from director.card.progress_layout import ICON_SIDE, ICON_TOP, ICON_X, layout_progress
from director.card.progress_state import ProgressContent
from director.card.render import RenderResult, _rgb, measure, paint_op

FRAME = 1088


class ProgressRenderer:
    def __init__(self, size: int) -> None:
        self._size = size
        self._k = size / FRAME

    def render(self, content: ProgressContent) -> RenderResult:
        icon = monogram(content.title, content.title)
        frame = Image.new("RGB", (self._size, self._size), _rgb(BG))
        paint_glow(frame, glow_color(icon))
        paint_icon(frame, icon, ICON_X, ICON_TOP, ICON_SIDE, self._k)
        for op in layout_progress(content, measure):
            paint_op(frame, op, self._k)
        return RenderResult(frame, content, ())
