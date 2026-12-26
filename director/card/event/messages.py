"""The fine print: one short message at a time, small, near the bottom edge. Every one is drawn once, at setup."""

from __future__ import annotations

from collections.abc import Iterable

from PIL import Image, ImageDraw, ImageFilter

from director.card.event.choreography import messages_at
from director.card.event.geometry import CENTRE, SIDE
from director.card.event.layer import Layer, tinted
from director.card.event.text import FINE_PRINT, fit_line, plain

SONG_RISE = 30  # a card with messages has its song this much higher, to make room
_COLOUR, _SHADE = (246, 228, 196), (4, 13, 20)
_INK = [round(v * .8) for v in range(256)]  # a little see-through
_SPREAD = [min(255, v * 3) for v in range(256)]  # the blur of thin strokes, made dark enough
_BASE = 1056
_WIDTH = 960
_ABOVE, _BELOW = 56, 40  # from the baseline: room for the words and the shade around them


def _message(text: str) -> Layer:
    fitted = fit_line(text, FINE_PRINT, _WIDTH)
    ink = Image.new("L", (SIDE, _ABOVE + _BELOW), 0)
    ImageDraw.Draw(ink).text((CENTRE, _ABOVE), fitted.text, font=fitted.font, fill=255, anchor="ms")
    shade = ink.filter(ImageFilter.GaussianBlur(7)).point(_SPREAD)
    picture = Image.alpha_composite(tinted(shade, _SHADE), tinted(ink.point(_INK), _COLOUR))
    return Layer.of(picture, (0, _BASE - _ABOVE))


def message_layers(messages: Iterable[str]) -> tuple[Layer, ...]:
    """Each message ready to be laid over a frame, without those in which nothing can be drawn."""
    return tuple(_message(text) for text in map(plain, messages) if text)


def draw_messages(layers: tuple[Layer, ...], frame: Image.Image, t: float) -> None:
    for i, alpha in messages_at(t, len(layers)):
        layers[i].draw(frame, alpha)
