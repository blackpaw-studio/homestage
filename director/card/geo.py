"""Web Mercator in design units: one XYZ tile is 512 units.

At 1088 output (k = 0.5037) a standard 256 px tile draws at about 1:1. `fit` picks the
largest integer zoom at which every point sits at least `pad` inside the map, centred on
their midpoint; a lone point (home unknown) centres at SINGLE_POINT_ZOOM. Longitudes are
unwrapped so points across the antimeridian take the short way round; tile x wraps.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

TILE = 512
MAX_ZOOM = 16
MIN_ZOOM = 2  # the world is 2048 units wide here, so the 2016-wide map never shows it twice
SINGLE_POINT_ZOOM = 15
MAX_LAT = 85.0511287798066  # Web Mercator's square-world limit

LatLon = tuple[float, float]


def lonlat_to_px(lat: float, lon: float, z: int) -> tuple[float, float]:
    """World position in design units at zoom z; latitude clamps to the Mercator limit."""
    n = 2 ** z * TILE
    phi = math.radians(max(-MAX_LAT, min(MAX_LAT, lat)))
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.log(math.tan(phi) + 1.0 / math.cos(phi)) / math.pi) / 2.0 * n
    return x, y


@dataclass(frozen=True)
class View:
    """A map area of w × h design units whose top-left sits at world (left, top) at `zoom`."""

    zoom: int
    left: float
    top: float
    w: float
    h: float

    def to_area(self, lat: float, lon: float) -> tuple[float, float]:
        """A point's position inside the map area, choosing the world copy nearest the view."""
        x, y = lonlat_to_px(lat, lon, self.zoom)
        world = 2 ** self.zoom * TILE
        centre = self.left + self.w / 2
        x += round((centre - x) / world) * world
        return x - self.left, y - self.top


class TileRef(NamedTuple):
    z: int
    x: int  # wrapped into [0, 2^z)
    y: int
    dx: float  # the tile's top-left inside the map area, design units
    dy: float


def _unwrapped(points: Sequence[LatLon]) -> list[LatLon]:
    """Shift longitudes by ±360 so every point is within 180° of the first."""
    lon0 = points[0][1]
    return [(lat, lon - 360.0 * round((lon - lon0) / 360.0)) for lat, lon in points]


def fit(points: Sequence[LatLon], w: float, h: float, pad: float, max_zoom: int = MAX_ZOOM) -> View:
    if not points:
        raise ValueError("fit needs at least one point")
    pts = _unwrapped(points)
    zoom = min(SINGLE_POINT_ZOOM, max_zoom) if len(pts) == 1 else _largest_zoom(pts, w - 2 * pad, h - 2 * pad,
                                                                                max_zoom)
    xs, ys = zip(*(lonlat_to_px(lat, lon, zoom) for lat, lon in pts))
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return View(zoom, cx - w / 2, cy - h / 2, w, h)


def _largest_zoom(pts: Sequence[LatLon], span_w: float, span_h: float, max_zoom: int) -> int:
    for z in range(max_zoom, MIN_ZOOM - 1, -1):
        xs, ys = zip(*(lonlat_to_px(lat, lon, z) for lat, lon in pts))
        if max(xs) - min(xs) <= span_w and max(ys) - min(ys) <= span_h:
            return z
    return MIN_ZOOM


def tiles_for(view: View) -> list[TileRef]:
    """Every tile the view overlaps, x wrapped, rows above or below the world left out."""
    n = 2 ** view.zoom
    first_x, last_x = math.floor(view.left / TILE), math.floor((view.left + view.w - 1e-9) / TILE)
    first_y, last_y = math.floor(view.top / TILE), math.floor((view.top + view.h - 1e-9) / TILE)
    return [
        TileRef(view.zoom, tx % n, ty, tx * TILE - view.left, ty * TILE - view.top)
        for ty in range(max(first_y, 0), min(last_y, n - 1) + 1)
        for tx in range(first_x, last_x + 1)
    ]


EARTH_RADIUS_M = 6371008.8  # IUGG mean radius


def haversine_m(a: LatLon, b: LatLon) -> float:
    """Great-circle distance in metres."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))
