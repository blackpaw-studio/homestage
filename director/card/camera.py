"""The delivery map camera: a continuous fit of the courier and home, eased.

Units follow the mockup: a 1088 px frame and the
512 px tile scheme, so camera zoom z_m is one more than the XYZ zoom of a 256 px tile. A camera
is the world position of the frame centre at zoom 0 (`cx`, `cy`, 512-unit world) plus `zoom`.

The target fits the visible points into the phase's padded box (`FIT_PAD`, copied from the
mockup's `JOBS["c-*"]`) with `zoom = log2(min(boxW/dx, boxH/dy))`, clamped to [Z_MIN, Z_MAX].
`ease` moves toward it exponentially (time constant EASE_TAU_S) in zoom (already log scale)
and in world-centre space, at most one frame's time and MAX_DZ of zoom per step, and snaps on the first frame,
after a gap over GAP_S, or once within ε of the target, so a settled camera is exactly equal
to its target and the frame stops changing.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from director.card import CARD_FPS
from director.card.geo import LatLon, lonlat_to_px
from director.rules import Phase

FRAME = 1088  # the mockup frame, output px at the HomeView's real size
WORLD = 512  # world units at zoom 0 (the 512 px tile scheme)
Z_MIN, Z_MAX = 11.0, 16.5  # city level .. street level, 512 px scheme
EASE_TAU_S = 1.5
MAX_DZ = 0.5  # zoom per eased step: at 2 fps a 2.7-level phase change takes ≥ 6 frames
GAP_S = 30.0  # a pause longer than this snaps instead of easing from a stale view
MAX_STEP_S = 1.0 / CARD_FPS  # an eased step never covers more than one frame's time
Z_EPS = 0.002
PX_EPS = 0.25  # snap once the centre is this close (frame px at the target zoom)

# (top, right, bottom, left) frame px the fitted points stay inside, per phase (mockup JOBS c-*).
FIT_PAD: dict[Phase, tuple[int, int, int, int]] = {
    "preparing": (190, 120, 636, 120),
    "picking_up": (190, 120, 636, 120),
    "on_the_way": (190, 120, 636, 120),
    "nearby": (190, 140, 636, 140),
    "at_door": (200, 260, 818, 260),
}
# A lone point (home unknown, or nothing else to show) has no span to fit.
LONE_ZOOM: dict[Phase, float] = {"preparing": Z_MIN, "picking_up": Z_MIN, "on_the_way": 13.0, "nearby": 15.0, "at_door": Z_MAX}


@dataclass(frozen=True)
class Camera:
    zoom: float
    cx: float  # frame centre, world units at zoom 0
    cy: float


def world0(point: LatLon) -> tuple[float, float]:
    return lonlat_to_px(point[0], point[1], 0)


def _unwrap(xs: Sequence[float]) -> list[float]:
    """World x values shifted by ±WORLD so each is within half a world of the first."""
    return [x - WORLD * round((x - xs[0]) / WORLD) for x in xs]


def target_camera(phase: Phase, points: Sequence[LatLon]) -> Camera:
    if not points:
        raise ValueError("the camera needs at least one point")
    top, right, bottom, left = FIT_PAD[phase]
    box_w, box_h = FRAME - left - right, FRAME - top - bottom
    ws = [world0(p) for p in points]
    xs, ys = _unwrap([x for x, _ in ws]), [y for _, y in ws]
    dx, dy = max(xs) - min(xs), max(ys) - min(ys)
    if len(points) == 1:
        zoom = LONE_ZOOM[phase]
    else:
        zoom = min(math.log2(box_w / dx) if dx else Z_MAX, math.log2(box_h / dy) if dy else Z_MAX)
    zoom = max(Z_MIN, min(Z_MAX, zoom))
    scale = 2 ** zoom
    # The points' midpoint sits at the centre of the padded box; shift to the frame centre.
    mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    box_cx, box_cy = left + box_w / 2, top + box_h / 2
    return Camera(zoom, (mx - (box_cx - FRAME / 2) / scale) % WORLD, my - (box_cy - FRAME / 2) / scale)


def project(cam: Camera, point: LatLon) -> tuple[float, float]:
    """A point's position in the 1088 frame, unrounded, on the world copy nearest the camera."""
    x, y = world0(point)
    x -= WORLD * round((x - cam.cx) / WORLD)
    scale = 2 ** cam.zoom
    return (x - cam.cx) * scale + FRAME / 2, (y - cam.cy) * scale + FRAME / 2


def ease(current: Camera | None, target: Camera, dt: float) -> Camera:
    """One step toward `target` after `dt` seconds."""
    if current is None or dt > GAP_S:
        return target
    tx = target.cx - WORLD * round((target.cx - current.cx) / WORLD)  # the target's copy nearest the camera
    if _close(current, Camera(target.zoom, tx, target.cy)):
        return target
    # One frame at most: after a quiet spell (the feed renders nothing once settled) the next
    # target still eases in from where the camera rests instead of landing in one step.
    a = 1 - math.exp(-min(max(dt, 0.0), MAX_STEP_S) / EASE_TAU_S)
    dz = max(-MAX_DZ, min(MAX_DZ, (target.zoom - current.zoom) * a))
    return Camera(current.zoom + dz, (current.cx + (tx - current.cx) * a) % WORLD,
                  current.cy + (target.cy - current.cy) * a)


def _close(a: Camera, b: Camera) -> bool:
    scale = 2 ** b.zoom
    return abs(a.zoom - b.zoom) < Z_EPS and math.hypot((a.cx - b.cx) * scale, (a.cy - b.cy) * scale) < PX_EPS


# ---- tiles ---------------------------------------------------------------------------------------

TILE_PX = 256  # the XYZ tile size the URL template serves (an @2x source is 512 px of it)
LEVEL_HYSTERESIS = 0.15  # zooming out keeps the finer tile level until this far below its boundary


@dataclass(frozen=True)
class PlacedTile:
    z: int
    x: int  # wrapped into [0, 2^z)
    y: int
    left: float  # frame px (1088 units), unrounded
    top: float
    size: float  # TILE_PX · 2^frac: a downsample of an @2x source


def tile_level(zoom: float, previous: int | None) -> int:
    """The XYZ level for camera zoom z_m: floor(z_m) + 1, held while zooming out until
    LEVEL_HYSTERESIS below the boundary (a slight downscale), switched up at once (never upscaled)."""
    level = math.floor(zoom) + 1
    if previous is not None and level < previous and zoom >= previous - 1 - LEVEL_HYSTERESIS:
        return previous
    return level


def tiles_for_camera(cam: Camera, level: int) -> list[PlacedTile]:
    """Every level-`level` tile the frame overlaps, x wrapped, rows outside the world left out."""
    scale = 2 ** cam.zoom
    span = WORLD / 2 ** level  # one tile, world units at zoom 0
    left, top = cam.cx - FRAME / 2 / scale, cam.cy - FRAME / 2 / scale
    right, bottom = left + FRAME / scale, top + FRAME / scale
    n = 2 ** level
    size = span * scale
    return [
        PlacedTile(level, tx % n, ty, (tx * span - cam.cx) * scale + FRAME / 2, (ty * span - cam.cy) * scale + FRAME / 2,
                   size)
        for ty in range(max(math.floor(top / span), 0), min(math.floor((bottom - 1e-12) / span), n - 1) + 1)
        for tx in range(math.floor(left / span), math.floor((right - 1e-12) / span) + 1)
    ]


def wanted_tiles(cam: Camera, target: Camera, level: int) -> tuple[tuple[int, int, int], ...]:
    """(z, x, y) for the current view, then the target view's, so they prefetch while easing."""
    refs = [(t.z, t.x, t.y) for t in tiles_for_camera(cam, level)]
    if target != cam:
        refs += [(t.z, t.x, t.y) for t in tiles_for_camera(target, tile_level(target.zoom, level))]
    return tuple(dict.fromkeys(refs))
