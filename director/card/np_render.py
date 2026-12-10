"""The Now Playing card's painter, ported from the v2 design mockup.

Every frame is painted at 2× and downsampled with LANCZOS, as the design is. Text, rects and dots
go through the shared op painter; the wash, scrims and artwork are the design's recipes, the
scrims built with the delivery card's row masks.

The static layer (wash, scrims, artwork, text block, clock) is painted once per item and minute
and kept at both scales. While something plays, each frame repaints the moving ops (bar and times)
over the 2× layer and downsamples only the bottom band, so a frame costs a band, not a card.
`paint()` is the one-pass reference the cache must equal.
"""

from __future__ import annotations

import colorsys
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime, tzinfo

from PIL import Image, ImageChops, ImageFilter

from director.card.delivery_render import row_mask
from director.card.fonts import load_font
from director.card.format import wall_clock
from director.card.layout import BG, js_round
from director.card.np_icon import glow_color, paint_glow, paint_icon
from director.card.np_crop import CENTRED, cover_placement
from director.card.np_layout import (
    FRAME,
    Art,
    ArtInfo,
    Bleed,
    Cap,
    Glow,
    Halo,
    Icon,
    IconInfo,
    Measure,
    NpMedia,
    NpOp,
    NpOps,
    Scrim,
    Wash,
    content_for,
    layout_now_playing,
)
from director.card.render import RenderResult, _rgb, paint_op, rounded_mask
from director.now_playing_state import NpState

SS = 2  # paint scale over the output
WASH_SIDE, WASH_BLUR = 24, 6
TINT_LIGHTNESS, TINT_SATURATION = 0.14, 0.45
BAND_TOP = 936  # frame px: every moving op (the bar at 956, the times at 1032) lies below this
BAND_MARGIN = 8  # output rows repainted above the band and dropped: LANCZOS at 2:1 reaches 3

IconSource = Callable[[str | None], Image.Image | None]  # bundle id -> its icon, from memory or disk only


def icon_image(icons: IconSource | None, app_id: str | None) -> Image.Image | None:
    """The app's real icon, or None: with none, the card draws no icon at all."""
    return icons(app_id) if icons is not None and app_id else None


def metrics(k: float) -> tuple[Measure, Cap]:
    """Advance width and cap height in frame px, read from the faces at the paint scale `k` (px per frame px)."""

    def measure(s: str, px: float, weight: int) -> float:
        return load_font(weight, js_round(px * k)).getlength(s) / k

    def cap(px: float, weight: int) -> int:
        return round(-load_font(weight, js_round(px * k)).getbbox("H", anchor="ls")[1] / k)

    return measure, cap


def tint(image: Image.Image) -> str:
    """The artwork's mean colour, same hue, saturation capped, lightness set (design make_art.py)."""
    r, g, b = image.convert("RGB").resize((1, 1), Image.LANCZOS).getpixel((0, 0))
    h, _, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    rgb = colorsys.hls_to_rgb(h, TINT_LIGHTNESS, min(s, TINT_SATURATION))
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)


def cover(image: Image.Image, w: int, h: int, top_bias: float = CENTRED) -> Image.Image:
    c = cover_placement(image.width, image.height, w, h, top_bias)
    return image.resize((c.width, c.height), Image.LANCZOS).crop((c.x, c.y, c.x + w, c.y + h))


def _ramp(y: float, y0: float, y1: float, a0: float, a1: float) -> float:
    """a0 above y0, linear to a1 at y1, a1 below."""
    return a0 + (a1 - a0) * max(0.0, min(1.0, (y - y0) / max(1e-6, y1 - y0)))


def _wash(op: Wash, artwork: Image.Image, size: tuple[int, int]) -> Image.Image:
    small = cover(artwork.convert("RGB"), WASH_SIDE, WASH_SIDE).filter(ImageFilter.GaussianBlur(WASH_BLUR))
    big = small.resize(size, Image.BICUBIC)
    return Image.blend(Image.new("RGB", size, _rgb(op.tint)), big, op.mix)


def _scrim(canvas: Image.Image, op: Scrim, k: float) -> None:
    mask = row_mask(canvas.width, canvas.height, lambda y: _ramp(y, op.y0, op.y1, op.a0, op.a1), 1 / k)
    canvas.paste(_rgb(op.color), (0, 0, *canvas.size), mask)


def _halo(canvas: Image.Image, op: Halo, k: float) -> None:
    """The text's glyphs as a blurred dark mask, in a band around the text only."""
    pad = js_round((op.blur * 3 + op.text.size) * k)
    y0 = max(0, js_round(op.text.base * k) - pad)
    y1 = min(canvas.height, js_round(op.text.base * k) + pad)
    band = Image.new("RGB", (canvas.width, y1 - y0), "black")
    paint_op(band, replace(op.text, base=op.text.base - y0 / k, color="#ffffff"), k)
    mask = band.convert("L").filter(ImageFilter.GaussianBlur(op.blur * k / 2))
    mask = mask.point(lambda v: min(255, round(v * 2 * op.alpha)))  # the blur thins a small glyph: boost, capped
    canvas.paste((0, 0, 0), (0, y0, canvas.width, y1), mask)


def _art(canvas: Image.Image, op: Art, artwork: Image.Image, k: float) -> None:
    x, y, w, h = (js_round(v * k) for v in (op.x, op.y, op.w, op.h))
    mask = rounded_mask((w, h), op.r * k) if op.r else Image.new("L", (w, h), 255)
    if op.shadow is not None:
        shadow = Image.new("L", canvas.size, 0)
        shadow.paste(js_round(255 * op.shadow.alpha), (x, y + js_round(op.shadow.dy * k)), mask)
        canvas.paste((0, 0, 0), (0, 0, *canvas.size), shadow.filter(ImageFilter.GaussianBlur(op.shadow.blur * k / 2)))
    if op.fade is not None:
        y0, y1 = op.fade
        mask = ImageChops.multiply(mask, row_mask(w, h, lambda r: _ramp(r, y0 - op.y, y1 - op.y, 1.0, 0.0), 1 / k))
    canvas.paste(cover(artwork.convert("RGB"), w, h), (x, y), mask)


def _bleed(canvas: Image.Image, op: Bleed, artwork: Image.Image, k: float) -> None:
    """The design's bleed: cover-fit with the crop biased to the top, the foot faded out."""
    x, y, w, h = (js_round(v * k) for v in (op.x, op.y, op.w, op.h))
    y0, y1 = op.fade
    foot = row_mask(w, h, lambda r: _ramp(r, y0 - op.y, y1 - op.y, 1.0, 0.0), 1 / k)
    canvas.paste(cover(artwork.convert("RGB"), w, h, op.crop_top), (x, y), foot)


def _paint(canvas: Image.Image, ops: Iterable[NpOp], artwork: Image.Image | None, k: float,
           icon: Image.Image | None = None) -> Image.Image:
    for op in ops:
        if isinstance(op, Glow):
            paint_glow(canvas, op.color)
        elif isinstance(op, Icon):
            if icon is not None:
                paint_icon(canvas, icon, op.x, op.y, op.side, k)
        elif isinstance(op, Wash):
            canvas = _wash(op, artwork, canvas.size) if artwork is not None else canvas
        elif isinstance(op, Scrim):
            _scrim(canvas, op, k)
        elif isinstance(op, Halo):
            _halo(canvas, op, k)
        elif isinstance(op, Art):
            if artwork is not None:
                _art(canvas, op, artwork, k)
        elif isinstance(op, Bleed):
            if artwork is not None:
                _bleed(canvas, op, artwork, k)
        else:
            paint_op(canvas, op, k)
    return canvas


def paint(ops: NpOps, artwork: Image.Image | None, size: int, icon: Image.Image | None = None) -> Image.Image:
    """The whole frame in one pass: static then moving ops at 2×, downsampled to `size`."""
    big = _paint(Image.new("RGB", (SS * size, SS * size), _rgb(BG)), (*ops.static, *ops.moving), artwork,
                 SS * size / FRAME, icon)
    return big.resize((size, size), Image.LANCZOS)


@dataclass(frozen=True)
class _Layer:
    key: tuple
    artwork: Image.Image | None  # held so its identity in the key stays unique
    icon: Image.Image | None  # likewise
    big: Image.Image  # the static ops at 2×; never modified
    small: Image.Image  # downsampled; never modified


class NowPlayingRenderer:
    def __init__(self, size: int, tz: tzinfo, icons: IconSource | None = None) -> None:
        self._size = size
        self._tz = tz
        self._icons = icons
        self._glow: tuple[Image.Image, str] | None = None
        self._k = SS * size / FRAME
        self._measure, self._cap = metrics(self._k)
        self._keep = math.floor(BAND_TOP * size / FRAME)  # the first output row taken from the band
        self._band = max(0, self._keep - BAND_MARGIN)  # the first output row the band repaints
        self._tint: tuple[Image.Image, str] | None = None
        self._layer: _Layer | None = None

    def render(self, state: NpState, now: datetime, *, artwork: Image.Image | None, device: str) -> RenderResult:
        """One frame for one Apple TV. `artwork` is the current item's (None: the no-artwork layout)."""
        art = None if artwork is None else ArtInfo(artwork.width, artwork.height, self._tint_of(artwork))
        content = content_for(state, now, wall_clock(now, self._tz), device, art)
        icon = None
        if isinstance(content, NpMedia):
            icon = icon_image(self._icons, state.app_id)
            if icon is not None:
                content = replace(content, icon=IconInfo(self._glow_of(icon)))
        ops = layout_now_playing(content, self._measure, self._cap)
        layer = self._static(ops.static, artwork, icon)
        image = self._with_moving(layer, ops.moving) if ops.moving else layer.small.copy()
        animating = isinstance(content, NpMedia) and not content.paused and content.duration is not None
        return RenderResult(image, content, (), None, animating)

    def _tint_of(self, artwork: Image.Image) -> str:
        if self._tint is None or self._tint[0] is not artwork:
            self._tint = (artwork, tint(artwork))
        return self._tint[1]

    def _glow_of(self, icon: Image.Image) -> str:
        if self._glow is None or self._glow[0] is not icon:
            self._glow = (icon, glow_color(icon))
        return self._glow[1]

    def _static(self, ops: tuple[NpOp, ...], artwork: Image.Image | None, icon: Image.Image | None) -> _Layer:
        key = (ops, id(artwork), id(icon))
        if self._layer is None or self._layer.key != key:
            side = SS * self._size
            big = _paint(Image.new("RGB", (side, side), _rgb(BG)), ops, artwork, self._k, icon)
            self._layer = _Layer(key, artwork, icon, big, big.resize((self._size, self._size), Image.LANCZOS))
        return self._layer

    def _with_moving(self, layer: _Layer, ops: tuple[NpOp, ...]) -> Image.Image:
        size, top = self._size, self._band
        big = _paint(layer.big.copy(), ops, None, self._k)
        band = big.crop((0, SS * top, SS * size, SS * size)).resize((size, size - top), Image.LANCZOS)
        frame = layer.small.copy()
        frame.paste(band.crop((0, self._keep - top, size, size - top)), (0, self._keep))
        return frame
