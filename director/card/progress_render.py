"""Paints the progress card: background, the icon's glow, the monogram icon, then the layout's ops.

Everything is in the 1088 px frame, scaled by size / 1088 and rounded once at paint time. The
icon is always the title's monogram, so a card keeps one colour (and one glow) for its title.

With a picture (an image or camera entity) it fills the frame instead, centre-cropped (or cropped to the
card's `image_crop`), under the
delivery card's top scrim and a bottom scrim behind the progress block; the glow is left out. A
camera's picture also gets the "Snapshot" chip, when the time it was taken is known.
"""

from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Protocol

from PIL import Image

from director.card.delivery_render import FRAME as _DESIGN
from director.card.delivery_render import SCRIM_TOP, _ramp, row_mask
from director.card.layout import BG
from director.card.np_icon import glow_color, monogram, paint_glow, paint_icon
from director.card.progress_layout import ICON_SIDE, ICON_TOP, ICON_X, layout_progress, snapshot_chip
from director.card.progress_state import ProgressContent
from director.card.render import RenderResult, _rgb, _square, measure, paint_op

FRAME = 1088
# Held to the bottom edge: the block's text is on it. At 0.85 the grey text keeps 4.5:1 over even a white picture.
PHOTO_SCRIM_BOTTOM = (320, 520, 0.0, 0.85)


class SquareCrop(Protocol):
    x: int
    y: int
    size: int


def photo_backdrop(image: Image.Image, size: int, crop: SquareCrop | None = None) -> Image.Image:
    """The picture as the card's background: the crop square of it (else its centred square), scaled to
    `size`, under the top scrim and the bottom scrim. A crop that doesn't fit the picture (the camera
    changed resolution) is ignored."""
    square = _crop_square(image, crop)
    photo = square.convert("RGB").resize((size, size), Image.LANCZOS)
    scrim = row_mask(size, size, lambda y: max(_ramp(y, SCRIM_TOP, False), _ramp(y, PHOTO_SCRIM_BOTTOM, True)),
                     _DESIGN / size)
    return Image.composite(Image.new("RGB", (size, size), _rgb(BG)), photo, scrim)


def _crop_square(image: Image.Image, crop: SquareCrop | None) -> Image.Image:
    if crop is not None and crop.x + crop.size <= image.width and crop.y + crop.size <= image.height:
        return image.crop((crop.x, crop.y, crop.x + crop.size, crop.y + crop.size))
    return _square(image)


class ProgressRenderer:
    def __init__(self, size: int, tz: tzinfo) -> None:
        self._size = size
        self._k = size / FRAME
        self._tz = tz

    def render(self, content: ProgressContent, image: Image.Image | None = None, image_at: datetime | None = None,
               camera: bool = False, crop: SquareCrop | None = None) -> RenderResult:
        icon = monogram(content.title, content.title)
        frame = self._backdrop(image, crop)
        if image is None:
            paint_glow(frame, glow_color(icon))
        paint_icon(frame, icon, ICON_X, ICON_TOP, ICON_SIDE, self._k)
        ops = layout_progress(content, measure)
        if image is not None and camera and image_at is not None:
            ops += snapshot_chip(image_at, self._tz, measure)
        for op in ops:
            paint_op(frame, op, self._k)
        return RenderResult(frame, content, ())

    def _backdrop(self, image: Image.Image | None, crop: SquareCrop | None) -> Image.Image:
        if image is None:
            return Image.new("RGB", (self._size, self._size), _rgb(BG))
        return photo_backdrop(image, self._size, crop)
