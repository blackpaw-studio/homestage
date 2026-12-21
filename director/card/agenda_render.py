"""Paints the agenda card: the background, then the layout's ops, in the 1088 px frame scaled and rounded once."""

from __future__ import annotations

from PIL import Image

from director.card.agenda_layout import layout_agenda
from director.card.agenda_state import AgendaContent
from director.card.layout import BG
from director.card.render import RenderResult, _rgb, measure, paint_op

FRAME = 1088


class AgendaRenderer:
    def __init__(self, size: int) -> None:
        self._size = size
        self._k = size / FRAME

    def render(self, content: AgendaContent) -> RenderResult:
        frame = Image.new("RGB", (self._size, self._size), _rgb(BG))
        for op in layout_agenda(content, measure):
            paint_op(frame, op, self._k)
        return RenderResult(frame, content, ())
