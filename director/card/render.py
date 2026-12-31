"""Paints an info card frame with Pillow, from the layout ops (director.card.layout).

Pure and synchronous: HA state, the fetched picture and cached tiles come in; a frame
plus the tiles it lacked come out, so the feed can fetch them and render again. Every
design unit is scaled by k = size / 2160 and rounded once, at paint time. Pillow's shapes
are aliased, so masks are drawn at 4× and downsampled with LANCZOS.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Protocol

from PIL import Image, ImageDraw

from director.activities.model import AGENDA_TODAY
from director.card.fonts import load_font
from director.card.format import field_value, is_instant
from director.card.geo import MAX_ZOOM, TILE, View, fit, tiles_for
from director.card.layout import (
    BG,
    DESIGN,
    GOLD,
    TEXT,
    TEXT2,
    CardContent,
    Dot,
    Op,
    Picture,
    Rect,
    Text,
    decide,
    js_round,
    layout_card,
)
from director.ha import EntityData
from director.map_tiles import MapTiles
from director.rules import Card, is_camera_entity

SUPERSAMPLE = 4
MAP_PAD = 200  # markers stay this far inside every map edge (design units)
HOME_OUTER, HOME_INNER, HOUSE_W = 108, 96, 44
HALO, KEYLINE, RING, CORE = 200, 84, 72, 52
HALO_ALPHA = 0.22
ATTR_SIZE, ATTR_PAD_X, ATTR_H, ATTR_R, ATTR_INSET, ATTR_ALPHA = 26, 18, 48, 14, 20, 0.78
ATTR_WEIGHT = 500

_ANCHORS = {"left": "ls", "center": "ms", "right": "rs"}  # every string is drawn at its baseline

TileLookup = Callable[[int, int, int], "Image.Image | None"]  # cached tiles only, never the network
LatLon = tuple[float, float]


class HaView(Protocol):
    @property
    def connected(self) -> bool: ...

    @property
    def home(self) -> LatLon | None: ...

    def entity(self, entity_id: str) -> EntityData | None: ...


@dataclass(frozen=True)
class RenderResult:
    image: Image.Image
    content: Any  # CardContent, DeliveryContent for a delivery card, ProgressContent for a progress card
    missing_tiles: tuple[tuple[int, int, int], ...]  # (z, x, y) the map wanted but the lookup lacked
    motion: Any = None  # delivery_render.Motion: pass it back to the next render to ease and crossfade
    animating: bool = False  # the next frame will differ even if nothing else changes


def _rgb(hex_color: str) -> tuple[int, int, int]:
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def measure(s: str, size: float, weight: int) -> float:
    """Advance width in design units: the face at the design size, basic layout (no kerning)."""
    return load_font(weight, js_round(size)).getlength(s)


def coords(entity: EntityData | None) -> LatLon | None:
    """(lat, lon) from an entity's attributes, or None when either is missing or not a finite number."""
    if entity is None:
        return None
    lat, lon = entity.attributes.get("latitude"), entity.attributes.get("longitude")
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (lat, lon))
    return (float(lat), float(lon)) if ok and -90 <= lat <= 90 and -180 <= lon <= 180 else None


class CardRenderer:
    def __init__(self, size: int, tz: tzinfo) -> None:
        from director.card.agenda_render import AgendaRenderer
        from director.card.briefing_render import BriefingRenderer
        from director.card.delivery_render import DeliveryRenderer
        from director.card.progress_render import ProgressRenderer

        self._size = size
        self._k = size / DESIGN
        self._tz = tz
        self._delivery = DeliveryRenderer(size, tz)
        self._progress = ProgressRenderer(size, tz)
        self._agenda = AgendaRenderer(size)
        self._briefing = BriefingRenderer(size)

    def render(self, card: Card, ha: HaView, now: datetime, *, image: Image.Image | None, tile: TileLookup,
               map_tiles: MapTiles, api_key: str | None, motion: Any = None,
               image_at: datetime | None = None) -> RenderResult:
        """`motion` is the previous delivery frame's (None: no history, so the camera snaps and
        nothing fades). Info cards, and a delivery card while HA is down, ignore it.
        `image_at` is when a camera still was taken: a progress card's "Snapshot" chip."""
        if card.layout == "event":  # a still with no song: the live card is drawn by EventFeed
            from director.card.event.still import render_still  # here: the event package imports this module
            from director.card.event_spec import event_spec

            spec = event_spec(card)
            if spec.kind == "new_year":
                from director.card.event.new_year.timeline import year_for

                return render_still(spec, None, self._size, year_for(now.astimezone(self._tz)))
            return render_still(spec, None, self._size)
        if card.layout == "agenda":  # the day is served in-process: it needs no Home Assistant connection
            from director.card.agenda_state import agenda_content

            return self._agenda.render(agenda_content(ha.entity(AGENDA_TODAY), now, self._tz))
        if card.layout == "briefing":  # as the agenda; its Home Assistant items are left out while HA is down
            from director.card.briefing_state import briefing_content

            return self._briefing.render(briefing_content(card, ha, now, self._tz))
        if card.layout == "delivery" and ha.connected:
            return self._delivery.render(card, ha, now, tile=tile, map_tiles=map_tiles, api_key=api_key,
                                         motion=motion)
        if card.layout == "progress" and ha.connected:
            from director.card.progress_state import progress_content

            progress = progress_content(card, ha, now, self._tz)
            if progress is not None:  # no usable end: the info layout below, never an error card
                return self._progress.render(progress, image, image_at, is_camera_entity(card.image_entity),
                                             card.image_crop)
        values = [field_value(ha.entity(f.entity_id), f.attribute, now, self._tz) for f in card.fields]
        timed = [is_instant(ha.entity(f.entity_id), f.attribute) for f in card.fields]
        tracker = coords(ha.entity(card.map.tracker_entity)) if card.map is not None else None
        content = decide(card, values, has_coords=tracker is not None, map_usable=map_tiles.usable(api_key),
                         has_image=image is not None, ha_connected=ha.connected, timed=timed)
        frame = Image.new("RGB", (self._size, self._size), _rgb(BG))
        missing: tuple[tuple[int, int, int], ...] = ()
        for op in layout_card(content, measure):
            if isinstance(op, Picture) and op.kind == "map" and tracker is not None:
                layer, missing = self._map_layer(op, tracker, ha.home, tile, map_tiles.attribution)
                self._paste_rounded(frame, layer, op)
            elif isinstance(op, Picture) and op.kind == "image" and image is not None:
                self._paste_rounded(frame, _square(image), op)
            else:
                self._paint(frame, op)
        return RenderResult(frame, content, missing)

    # ---- scaling --------------------------------------------------------------------------------

    def _px(self, v: float) -> int:
        return js_round(v * self._k)

    def _box(self, x: float, y: float, w: float, h: float) -> tuple[int, int, int, int]:
        """Pixel edges, each rounded once (so adjacent boxes never gap or overlap)."""
        return self._px(x), self._px(y), self._px(x + w), self._px(y + h)

    # ---- ops ------------------------------------------------------------------------------------

    def _paint(self, frame: Image.Image, op: Op) -> None:
        paint_op(frame, op, self._k)

    def _paste_rounded(self, frame: Image.Image, layer: Image.Image, op: Picture) -> None:
        x0, y0, x1, y1 = self._box(op.x, op.y, op.w, op.h)
        size = (x1 - x0, y1 - y0)
        fitted = layer if layer.size == size else layer.resize(size, Image.LANCZOS)
        flat = Image.new("RGB", size, _rgb(BG))
        flat.paste(fitted, (0, 0), fitted if fitted.mode == "RGBA" else None)
        frame.paste(flat, (x0, y0), rounded_mask(size, op.r * self._k))

    # ---- the map --------------------------------------------------------------------------------

    def _map_layer(self, op: Picture, tracker: LatLon, home: LatLon | None, tile: TileLookup,
                   attribution: str) -> tuple[Image.Image, tuple[tuple[int, int, int], ...]]:
        k = self._k
        points = [tracker, home] if home is not None else [tracker]
        view = fit(points, op.w, op.h, MAP_PAD, MAX_ZOOM)
        x0, y0, x1, y1 = self._box(op.x, op.y, op.w, op.h)
        layer = Image.new("RGB", (x1 - x0, y1 - y0), _rgb(BG))
        missing = []
        for ref in tiles_for(view):
            img = tile(ref.z, ref.x, ref.y)
            if img is None:
                missing.append((ref.z, ref.x, ref.y))
                continue
            left, top = self._px(op.x + ref.dx) - x0, self._px(op.y + ref.dy) - y0
            right, bottom = self._px(op.x + ref.dx + TILE) - x0, self._px(op.y + ref.dy + TILE) - y0
            cell = (right - left, bottom - top)
            img = img if img.size == cell else img.resize(cell, Image.LANCZOS)
            layer.paste(img, (left, top), img if img.mode == "RGBA" else None)
        if home is not None:
            hx, hy = self._area_px(view, home, op, x0, y0)
            home_marker(layer, hx, hy, k)
        cx, cy = self._area_px(view, tracker, op, x0, y0)
        courier_marker(layer, cx, cy, k)
        attribution_chip(layer, attribution, k)
        return layer, tuple(missing)

    def _area_px(self, view: View, point: LatLon, op: Picture, x0: int, y0: int) -> tuple[float, float]:
        """A point's exact (unrounded) pixel position inside the map layer."""
        ax, ay = view.to_area(*point)
        return (op.x + ax) * self._k - x0, (op.y + ay) * self._k - y0


# ---- ops ---------------------------------------------------------------------------------------------

def paint_op(frame: Image.Image, op: Op, k: float) -> None:
    """Paint a Text, Rect or Dot op whose units scale to pixels by k, each number rounded once."""
    def px(v: float) -> int:
        return js_round(v * k)

    if isinstance(op, Text):
        font = load_font(op.weight, px(op.size))
        ImageDraw.Draw(frame).text((px(op.x), px(op.base)), op.s, font=font, fill=_rgb(op.color),
                                   anchor=_ANCHORS[op.align])
    elif isinstance(op, Rect):
        x0, y0, x1, y1 = px(op.x), px(op.y), px(op.x + op.w), px(op.y + op.h)
        mask = rounded_mask((x1 - x0, y1 - y0), op.r * k)
        if op.alpha < 1:
            mask = _scaled_alpha(mask, op.alpha)
        frame.paste(Image.new("RGB", mask.size, _rgb(op.fill)), (x0, y0), mask)
    elif isinstance(op, Dot):
        disc(frame, (op.x + op.d / 2) * k, (op.y + op.d / 2) * k, op.d * k, _rgb(op.fill))


# ---- shapes ----------------------------------------------------------------------------------------

def supersampled(size: tuple[int, int], draw_fn: Callable[[ImageDraw.ImageDraw, int], Any],
                 k: int = SUPERSAMPLE) -> Image.Image:
    """An antialiased L mask: draw at k×, downsample with LANCZOS."""
    big = Image.new("L", (size[0] * k, size[1] * k), 0)
    draw_fn(ImageDraw.Draw(big), k)
    return big.resize(size, Image.LANCZOS)


def rounded_mask(size: tuple[int, int], radius: float) -> Image.Image:
    w, h = size
    return supersampled(size, lambda d, k: d.rounded_rectangle([0, 0, w * k - 1, h * k - 1],
                                                               radius=radius * k, fill=255))


def _scaled_alpha(mask: Image.Image, alpha: float) -> Image.Image:
    return mask.point([js_round(v * alpha) for v in range(256)])


def disc(img: Image.Image, cx: float, cy: float, d: float, color: tuple[int, int, int], alpha: float = 1.0) -> None:
    """A filled circle of diameter d centred at (cx, cy) in pixels, antialiased."""
    box = math.ceil(d) + 4
    ox, oy = math.floor(cx - box / 2), math.floor(cy - box / 2)
    fx, fy = cx - ox, cy - oy  # the exact centre inside the mask box
    mask = supersampled((box, box), lambda dr, k: dr.ellipse(
        [(fx - d / 2) * k, (fy - d / 2) * k, (fx + d / 2) * k, (fy + d / 2) * k], fill=255))
    if alpha < 1:
        mask = _scaled_alpha(mask, alpha)
    img.paste(Image.new("RGB", (box, box), color), (ox, oy), mask)


def courier_marker(img: Image.Image, cx: float, cy: float, k: float,
                   sizes: tuple[float, float, float, float] = (HALO, KEYLINE, RING, CORE)) -> None:
    """Halo, keyline, ring and core diameters in the caller's units (scaled by k)."""
    halo, keyline, ring, core = sizes
    gold, bg, white = _rgb(GOLD), _rgb(BG), _rgb(TEXT)
    disc(img, cx, cy, halo * k, gold, alpha=HALO_ALPHA)
    disc(img, cx, cy, keyline * k, bg)
    disc(img, cx, cy, ring * k, white)
    disc(img, cx, cy, core * k, gold)


def home_marker(img: Image.Image, cx: float, cy: float, k: float,
                sizes: tuple[float, float, float] = (HOME_OUTER, HOME_INNER, HOUSE_W)) -> None:
    """Outer disc, inner disc and house glyph widths in the caller's units (scaled by k)."""
    outer, inner, house_w = sizes
    bg = _rgb(BG)
    disc(img, cx, cy, outer * k, bg)
    disc(img, cx, cy, inner * k, _rgb(TEXT))
    s = house_w * k
    box = math.ceil(s) + 4
    ox, oy = math.floor(cx - box / 2), math.floor(cy - box / 2)
    fx, fy = cx - ox - s / 2, cy - oy - s / 2  # the glyph's top-left inside the box

    def house(dr: ImageDraw.ImageDraw, m: int) -> None:
        x0, y0, w = fx * m, fy * m, s * m
        dr.polygon([(x0 + w / 2, y0), (x0 + w, y0 + w * 0.46), (x0, y0 + w * 0.46)], fill=255)
        dr.rectangle([x0 + w * 0.14, y0 + w * 0.42, x0 + w * 0.86, y0 + w * 0.94], fill=255)
        dr.rectangle([x0 + w * 0.42, y0 + w * 0.62, x0 + w * 0.58, y0 + w * 0.94], fill=0)

    img.paste(Image.new("RGB", (box, box), bg), (ox, oy), supersampled((box, box), house))


def attribution_chip(img: Image.Image, text: str, k: float) -> None:
    """Bottom-right inside the map, never ellipsized: a longer attribution makes a wider chip."""
    corner_chip(img, text, k, right=True)


def corner_chip(img: Image.Image, text: str, k: float, *, right: bool, fill: str = BG,
                side_inset: float = ATTR_INSET) -> None:
    """A translucent chip of `text` in the bottom-left or bottom-right corner of `img`.

    `side_inset` (design units) is its distance from the left or right edge; the bottom inset is fixed."""
    if not text:
        return
    font = load_font(ATTR_WEIGHT, js_round(ATTR_SIZE * k))
    w = js_round((font.getlength(text) / k + 2 * ATTR_PAD_X) * k)
    h, inset, side = js_round(ATTR_H * k), js_round(ATTR_INSET * k), js_round(side_inset * k)
    x0, y0 = (img.width - side - w if right else side), img.height - inset - h
    mask = _scaled_alpha(rounded_mask((w, h), ATTR_R * k), ATTR_ALPHA)
    img.paste(Image.new("RGB", (w, h), _rgb(fill)), (x0, y0), mask)
    ImageDraw.Draw(img).text((x0 + js_round(ATTR_PAD_X * k), y0 + h / 2), text, font=font, fill=_rgb(TEXT2),
                             anchor="lm")


def _square(image: Image.Image) -> Image.Image:
    """Centre-crop to a square (the paste scales it to the slot with LANCZOS)."""
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    return image.crop((left, top, left + side, top + side))


