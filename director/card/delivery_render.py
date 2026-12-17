"""Paints the delivery card, direction C · Lock Screen.

Order: the eased map backdrop (tiles at the camera's fractional scale), the markers, the
scrims in `bg`, then the overlay ops from director.card.delivery_layout. Everything is in the
mockup's 1088 px frame, scaled by size / 1088 and rounded once at paint time.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from functools import lru_cache

from PIL import Image

from director.card.camera import Camera, PlacedTile, ease, project, target_camera, tile_level, tiles_for_camera, wanted_tiles
from director.card.delivery_layout import DeliveryContent, layout_delivery
from director.card.delivery_phase import countdown_minutes, distance_text, phase_for
from director.card.fonts import load_font
from director.card.format import clock_time, humanize_code, instant, raw_text
from director.card.geo import LatLon, haversine_m
from director.card.layout import BG, TEXT, js_round
from director.card.render import (
    HaView,
    RenderResult,
    TileLookup,
    _rgb,
    coords,
    courier_marker,
    disc,
    home_marker,
    paint_op,
    supersampled,
)
from director.ha import EntityData
from director.map_tiles import MapTiles
from director.rules import Card, Phase

FRAME = 1088
AT_RESTAURANT: frozenset[Phase] = frozenset({"preparing", "picking_up"})  # courier still at the restaurant: its marker, and the bare name instead of "From …"


# Scrims: (start, end, alpha at start, alpha at end) in frame rows, linear between;
# the bottom ramp then holds its end alpha to the bottom edge.
SCRIM_TOP = (0, 240, 0.88, 0.0)
SCRIM_BOTTOM = (440, 640, 0.0, 0.96)
SCRIM_BOTTOM_DOOR = (280, 460, 0.0, 0.96)


def _ramp(y: float, ramp: tuple[float, float, float, float], hold: bool) -> float:
    start, end, a0, a1 = ramp
    if y < start:
        return 0.0 if hold else a0
    if y >= end:
        return a1 if hold else 0.0
    return a0 + (a1 - a0) * (y - start) / (end - start)


def row_mask(width: int, height: int, alpha_at: Callable[[float], float], k: float) -> Image.Image:
    """An L mask whose row y is 255 × alpha_at(y × k): a scrim's alpha by frame row, k frame px per row."""
    column = Image.new("L", (1, height))
    column.putdata([js_round(255 * alpha_at(y * k)) for y in range(height)])
    return column.resize((width, height), Image.NEAREST)


@lru_cache(maxsize=8)
def scrim_mask(size: int, door: bool) -> Image.Image:
    """The L mask (255 = bg) for both scrims at `size`. Cached: callers must not modify it."""
    bottom = SCRIM_BOTTOM_DOOR if door else SCRIM_BOTTOM
    return row_mask(size, size, lambda y: max(_ramp(y, SCRIM_TOP, False), _ramp(y, bottom, True)), FRAME / size)


def fade_scrim(size: int, old: Phase | None, new: Phase, t: float) -> Image.Image:
    """The scrim a crossfade frame shows: the old and new phases' masks blended at t."""
    new_mask = scrim_mask(size, new == "at_door")
    if old is None or t >= 1:
        return new_mask
    return Image.blend(scrim_mask(size, old == "at_door"), new_mask, t)


# ---- motion ---------------------------------------------------------------------------------------

CROSSFADE_S = 1.5  # a phase change crossfades over 3 frames at 2 fps


@dataclass(frozen=True)
class Fade:
    """A phase change in progress: the overlay of `old` fading out from `started`."""
    old: Phase
    started: datetime


@dataclass(frozen=True)
class Motion:
    """What the next frame eases and fades from. Frozen: each render returns a new one."""
    camera: Camera | None  # None when no map shows
    level: int | None  # the tile level, held with hysteresis
    phase: Phase  # the phase shown; the previous phase for hysteresis
    fade: Fade | None
    at: datetime


def fade_t(fade: Fade | None, now: datetime) -> float:
    """How far the new overlay has faded in, 0..1 (1 when nothing is fading)."""
    if fade is None:
        return 1.0
    return max(0.0, min(1.0, (now - fade.started).total_seconds() / CROSSFADE_S))


# ---- the inputs -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Inputs:
    status: str | None
    eta: datetime | None
    origin: str | None  # the restaurant, formatted
    origin_at: LatLon | None
    pin: str | None
    courier: LatLon | None
    home: LatLon | None


def read_inputs(card: Card, ha: HaView) -> Inputs:
    roles = card.delivery.roles if card.delivery is not None else None
    if roles is None:
        raise ValueError("a delivery card needs its delivery roles")

    def field(i: int | None) -> tuple[EntityData | None, str | None]:
        if i is None:
            return None, None
        f = card.fields[i]
        return ha.entity(f.entity_id), f.attribute

    status_e, status_a = field(roles.status)
    eta_e, eta_a = field(roles.eta)
    origin_e, origin_a = field(roles.origin)
    pin_e, pin_a = field(roles.pin)
    tracker = ha.entity(card.map.tracker_entity) if card.map is not None else None
    return Inputs(
        status=raw_text(status_e, status_a),
        eta=instant(eta_e, eta_a),
        origin=humanize_code(t) if (t := raw_text(origin_e, origin_a)) else None,
        origin_at=coords(origin_e),
        pin=raw_text(pin_e, pin_a),
        courier=coords(tracker),
        home=ha.home,
    )


def detail_line(phase: Phase, inputs: Inputs) -> str | None:
    """After the phase on the status line: the restaurant, then "From …", then the distance."""
    if phase == "nearby" and inputs.courier is not None and inputs.home is not None:
        return f"{distance_text(haversine_m(inputs.courier, inputs.home))} away"
    if inputs.origin is None:
        return None
    return inputs.origin if phase in AT_RESTAURANT else f"From {inputs.origin}"


def map_points(phase: Phase, inputs: Inputs) -> list[LatLon]:
    """What the camera fits: home, the courier, and the restaurant while preparing."""
    origin = (inputs.origin_at,) if phase in AT_RESTAURANT else ()
    return [p for p in (inputs.home, *origin, inputs.courier) if p is not None]


# ---- the renderer -----------------------------------------------------------------------------------

MAP_CACHE = 2  # base maps kept: the settled frame, and the one before it
COURIER_SIZES = (120, 52, 44, 30)  # halo, keyline, ring, core (mockup, 1088 px)
HOME_SIZES = (64, 56, 26)  # outer, inner, house glyph
STORE_OUTER, STORE_INNER, STORE_R_OUTER, STORE_R_INNER, STORE_DOT = 56, 48, 16, 13, 16


class DeliveryRenderer:
    def __init__(self, size: int, tz: tzinfo) -> None:
        self._size = size
        self._k = size / FRAME
        self._tz = tz
        # key -> (layer, the tile images it was built from: held so their ids in the key stay unique)
        self._maps: OrderedDict[tuple, tuple[Image.Image, tuple]] = OrderedDict()
        self.resample = Image.LANCZOS  # the tile filter while the camera moves (perf gate: BILINEAR)

    def render(self, card: Card, ha: HaView, now: datetime, *, tile: TileLookup, map_tiles: MapTiles,
               api_key: str | None, motion: Motion | None) -> RenderResult:
        inputs = read_inputs(card, ha)
        mapping = card.delivery.status_phases if card.delivery is not None else {}
        wanted = phase_for(inputs.status, mapping, inputs.courier, inputs.home, motion.phase if motion else None)
        phase = _shown_phase(motion, wanted, now)
        fade = _next_fade(motion, phase, now)
        points = map_points(phase, inputs) if map_tiles.usable(api_key) else []
        cam = target = level = None
        missing: tuple[tuple[int, int, int], ...] = ()
        if points:
            target = target_camera(phase, points)
            dt = (now - motion.at).total_seconds() if motion is not None and motion.camera is not None else None
            cam = target if dt is None else ease(motion.camera, target, dt)
            level = tile_level(cam.zoom, motion.level if motion is not None else None)
            missing = tuple(ref for ref in wanted_tiles(cam, target, level) if tile(*ref) is None)
        t = fade_t(fade, now)
        content = self._content(phase, inputs, now, map_tiles.attribution if cam is not None else None)
        backdrop = self._backdrop(cam, level, phase, inputs, tile, map_tiles.url_template, moving=cam != target)
        frame = self._compose(backdrop, content, inputs, now, cam is not None)
        if fade is not None and t < 1:
            old = self._compose(backdrop, self._content(fade.old, inputs, now, content.attribution), inputs, now,
                                cam is not None)
            frame = Image.blend(old, frame, t)
        animating = cam != target or (fade is not None and t < 1) or phase != wanted
        next_motion = Motion(cam, level, phase, fade if fade is not None and t < 1 else None, now)
        return RenderResult(frame, content, missing, next_motion, animating)

    # ---- content ------------------------------------------------------------------------------------

    def _content(self, phase: Phase, inputs: Inputs, now: datetime, attribution: str | None) -> DeliveryContent:
        return DeliveryContent(
            phase=phase,
            detail=detail_line(phase, inputs),
            minutes=countdown_minutes(inputs.eta, now),
            eta=clock_time(inputs.eta, self._tz) if inputs.eta is not None else None,
            pin=inputs.pin,
            attribution=attribution or None,
        )

    def _compose(self, backdrop: Image.Image | None, content: DeliveryContent, inputs: Inputs, now: datetime,
                 has_map: bool) -> Image.Image:
        bg = Image.new("RGB", (self._size, self._size), _rgb(BG))
        frame = Image.composite(bg, backdrop, scrim_mask(self._size, content.phase == "at_door")) \
            if backdrop is not None else bg
        for op in layout_delivery(content, measure_1088):
            paint_op(frame, op, self._k)
        return frame

    # ---- the map ------------------------------------------------------------------------------------

    def _backdrop(self, cam: Camera | None, level: int | None, phase: Phase, inputs: Inputs, tile: TileLookup,
                  template: str, moving: bool) -> Image.Image | None:
        if cam is None or level is None:
            return None
        placed = tiles_for_camera(cam, level)
        images = [tile(t.z, t.x, t.y) for t in placed]
        markers = self._markers(cam, phase, inputs)
        key = (self._size, template, cam, level, tuple(id(im) if im is not None else None for im in images), markers)
        hit = self._maps.get(key)
        if hit is not None:
            self._maps.move_to_end(key)
            return hit[0]
        layer = self._tiles_layer(placed, images, self.resample if moving else Image.LANCZOS)
        self._draw_markers(layer, markers)
        self._maps[key] = (layer, tuple(images))
        while len(self._maps) > MAP_CACHE:
            self._maps.popitem(last=False)
        return layer

    def _tiles_layer(self, placed: list[PlacedTile], images: list[Image.Image | None], resample: int) -> Image.Image:
        k = self._k
        layer = Image.new("RGB", (self._size, self._size), _rgb(BG))
        for t, img in zip(placed, images):
            if img is None:
                continue
            x0, y0 = js_round(t.left * k), js_round(t.top * k)
            x1, y1 = js_round((t.left + t.size) * k), js_round((t.top + t.size) * k)
            cell = (x1 - x0, y1 - y0)
            fitted = img if img.size == cell else img.resize(cell, resample)
            layer.paste(fitted, (x0, y0), fitted if fitted.mode == "RGBA" else None)
        return layer

    def _markers(self, cam: Camera, phase: Phase, inputs: Inputs) -> tuple:
        """(kind, x, y) in frame px, unrounded: the cache key and what `_draw_markers` paints."""
        k = self._k
        out = []
        for kind, point in (("home", inputs.home), ("store", inputs.origin_at if phase in AT_RESTAURANT else None),
                            ("courier", inputs.courier)):
            if point is not None:
                x, y = project(cam, point)
                out.append((kind, x * k, y * k))
        return tuple(out)

    def _draw_markers(self, layer: Image.Image, markers: tuple) -> None:
        k = self._k
        for kind, x, y in markers:
            if kind == "home":
                home_marker(layer, x, y, k, HOME_SIZES)
            elif kind == "store":
                store_marker(layer, x, y, k)
            else:
                courier_marker(layer, x, y, k, COURIER_SIZES)


def _shown_phase(motion: Motion | None, wanted: Phase, now: datetime) -> Phase:
    """The phase to draw: a change that arrives mid-crossfade waits for it to finish, so the frame
    never cuts from a half-blended pair to a new one."""
    if motion is not None and motion.phase != wanted and fade_t(motion.fade, now) < 1:
        return motion.phase
    return wanted


def _next_fade(motion: Motion | None, phase: Phase, now: datetime) -> Fade | None:
    if motion is None:
        return None
    if motion.phase != phase:
        return Fade(motion.phase, now)
    return motion.fade if fade_t(motion.fade, now) < 1 else None


def measure_1088(s: str, size: float, weight: int) -> float:
    """Advance width in frame px at the mockup size (1088), basic layout."""
    return load_font(weight, js_round(size)).getlength(s)


def store_marker(img: Image.Image, cx: float, cy: float, k: float) -> None:
    """A rounded square, so the restaurant never reads as a person or as home (mockup)."""
    for side, radius, color in ((STORE_OUTER, STORE_R_OUTER, BG), (STORE_INNER, STORE_R_INNER, TEXT)):
        s = side * k
        box = math.ceil(s) + 4
        ox, oy = math.floor(cx - box / 2), math.floor(cy - box / 2)
        fx, fy = cx - ox - s / 2, cy - oy - s / 2
        mask = supersampled((box, box), lambda d, m, fx=fx, fy=fy, s=s, r=radius * k: d.rounded_rectangle(
            [fx * m, fy * m, (fx + s) * m, (fy + s) * m], radius=r * m, fill=255))
        img.paste(Image.new("RGB", (box, box), _rgb(color)), (ox, oy), mask)
    disc(img, cx, cy, STORE_DOT * k, _rgb(BG))
