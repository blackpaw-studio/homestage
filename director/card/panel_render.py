"""Paints the live-video panel's overlay frame: straight-alpha RGBA for ffmpeg's overlay filter.

The frame is FRAME wide and FRAME + PANEL_MAX_H tall:
- the top FRAME rows are what goes over the video: the top scrim, the clock's soft shadow and the
  clock, then the panel's tint, hairline edge and its text and bar. Everything else is clear;
- the rows below are the mask strip ffmpeg clips the frosted blur with. Its first PW columns carry
  the panel's rounded shape in their ALPHA (ffmpeg's `alphaextract` reads alpha), placed at the
  panel's offset inside the tallest panel's box, so a shorter panel is clipped to its own shape.

Every op is composited onto the frame as its own straight-alpha layer, so antialiased edges over
clear pixels keep their colour (no dark or grey fringe where ffmpeg blends them over the video).
"""

from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from director.card.delivery_layout import CLOCK, FRAME
from director.card.fonts import load_font
from director.card.layout import BG, TEXT, Op, Rect, Text
from director.card.panel_layout import (
    HAIRLINE_ALPHA, PANEL_INSET, PANEL_MAX_H, PANEL_R, PANEL_TINT, PW, PX, layout_panel)
from director.card.progress_state import PanelContent, panel_content
from director.card.render import _ANCHORS, HaView, RenderResult, _rgb, _scaled_alpha, measure, rounded_mask
from director.rules import Card

OVERLAY_SIZE = (FRAME, FRAME + PANEL_MAX_H)
# The top scrim behind the clock: bg at 0.70 held to row 150, then easing to clear at row 300.
SCRIM_HOLD, SCRIM_END, SCRIM_ALPHA = 150, 300, 0.70
SHADOW_ALPHA, SHADOW_BLUR, SHADOW_DROP = 150, 10, 2  # the clock's soft shadow, for a bright video
BLACK = (0, 0, 0)


class PanelRenderer:
    """Renders at the 1088 design size only: the composite's output is always FRAME square."""

    def render(self, content: PanelContent) -> Image.Image:
        frame = Image.new("RGBA", OVERLAY_SIZE, (0, 0, 0, 0))
        _composite(frame, _scrim(), BG, (0, 0))
        _clock(frame, content.clock)
        h, ops = layout_panel(content, measure)
        y0 = FRAME - PANEL_INSET - h
        shape = rounded_mask((PW, h), PANEL_R)
        _composite(frame, _scaled_alpha(shape, PANEL_TINT), BG, (PX, y0))
        _composite(frame, _hairline(PW, h), (255, 255, 255), (PX, y0))
        for op in ops:
            _paint(frame, op)
        strip = Image.new("L", (PW, PANEL_MAX_H), 0)
        strip.paste(shape, (0, PANEL_MAX_H - h))
        cell = Image.new("RGBA", (PW, PANEL_MAX_H), (0, 0, 0, 0))
        cell.putalpha(strip)
        frame.paste(cell, (0, FRAME))  # a paste, not a composite: the strip's alpha is the mask itself
        return frame


class PanelCardRenderer:
    """A stream overlay's progress card as a CardFeed renderer: the panel's RGBA overlay frame. The
    picture, tiles and motion a card renderer takes mean nothing here and are ignored."""

    def __init__(self, tz: tzinfo) -> None:
        self._tz = tz
        self._panel = PanelRenderer()

    def render(self, card: Card, ha: HaView, now: datetime, **_: Any) -> RenderResult:
        content = panel_content(card, ha, now, self._tz)
        return RenderResult(self._panel.render(content), content, ())


def _composite(frame: Image.Image, mask: Image.Image, color: str | tuple[int, int, int],
               at: tuple[int, int]) -> None:
    """Lay `color` over the frame at `at` with `mask` as its alpha (straight alpha "over")."""
    rgb = _rgb(color) if isinstance(color, str) else color
    layer = Image.new("RGBA", mask.size, (*rgb, 0))
    layer.putalpha(mask)
    frame.alpha_composite(layer, dest=at)


def _scrim() -> Image.Image:
    def alpha(y: int) -> float:
        if y < SCRIM_HOLD:
            return SCRIM_ALPHA
        return SCRIM_ALPHA * (SCRIM_END - y) / (SCRIM_END - SCRIM_HOLD)

    column = Image.new("L", (1, SCRIM_END))
    column.putdata([round(255 * alpha(y)) for y in range(SCRIM_END)])
    return column.resize((FRAME, SCRIM_END), Image.NEAREST)


def _clock(frame: Image.Image, clock: str) -> None:
    font = load_font(CLOCK.weight, CLOCK.size)
    shadow = Image.new("L", (FRAME, SCRIM_END), 0)
    ImageDraw.Draw(shadow).text((FRAME / 2, CLOCK.base + SHADOW_DROP), clock, font=font, fill=SHADOW_ALPHA,
                                anchor="ms")
    _composite(frame, shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR)), BLACK, (0, 0))
    _paint(frame, Text(FRAME / 2, CLOCK.base, CLOCK.size, CLOCK.weight, TEXT, clock, "center"))


def _hairline(w: int, h: int) -> Image.Image:
    """A 2 px ring at the panel's edge, white at HAIRLINE_ALPHA, so it reads as a surface over dark video."""
    inner = Image.new("L", (w, h), 0)
    inner.paste(rounded_mask((w - 4, h - 4), PANEL_R - 2), (2, 2))
    return _scaled_alpha(ImageChops.subtract(rounded_mask((w, h), PANEL_R), inner), HAIRLINE_ALPHA)


def _paint(frame: Image.Image, op: Op) -> None:
    """A Text or Rect op (design units are pixels here), as its own layer."""
    if isinstance(op, Text):
        font = load_font(op.weight, round(op.size))
        anchor = _ANCHORS[op.align]
        x, y = round(op.x), round(op.base)
        x0, y0, x1, y1 = ImageDraw.Draw(frame).textbbox((x, y), op.s, font=font, anchor=anchor)
        mask = Image.new("L", (x1 - x0, y1 - y0), 0)
        ImageDraw.Draw(mask).text((x - x0, y - y0), op.s, font=font, fill=255, anchor=anchor)
        _composite(frame, mask, op.color, (x0, y0))
    elif isinstance(op, Rect):
        x0, y0, x1, y1 = round(op.x), round(op.y), round(op.x + op.w), round(op.y + op.h)
        mask = rounded_mask((x1 - x0, y1 - y0), op.r)
        _composite(frame, _scaled_alpha(mask, op.alpha) if op.alpha < 1 else mask, op.fill, (x0, y0))
    else:
        raise TypeError(f"the panel draws no {type(op).__name__}")
