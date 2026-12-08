"""Web Mercator in design units: projection, auto-fit and the tiles a map view needs."""

import pytest

from director.card.geo import (
    MAX_LAT,
    MAX_ZOOM,
    SINGLE_POINT_ZOOM,
    TILE,
    fit,
    lonlat_to_px,
    tiles_for,
)

W, H, PAD = 2016, 1240, 200
HOME = (41.033944, -122.4309)
COURIER = (41.0434, -122.4193)


def test_the_origin_projects_to_the_world_centre_exactly():
    for z in (0, 5, 16):
        assert lonlat_to_px(0.0, 0.0, z) == (2 ** z * TILE / 2, 2 ** z * TILE / 2)


def test_a_known_point_lands_in_its_known_slippy_tile():
    # San Francisco; the OSM wiki formula (asinh form) puts it in tile 12/655/1583.
    x, y = lonlat_to_px(37.7749, -122.4194, 12)
    assert (int(x // TILE), int(y // TILE)) == (655, 1583)


def test_both_points_sit_inside_the_padded_map_after_a_fit():
    view = fit([COURIER, HOME], W, H, PAD, MAX_ZOOM)
    for point in (COURIER, HOME):
        x, y = view.to_area(*point)
        assert PAD <= x <= W - PAD and PAD <= y <= H - PAD
    zoomed_in = fit([COURIER, HOME], W, H, PAD, view.zoom + 1) if view.zoom < MAX_ZOOM else None
    if zoomed_in is not None:
        assert zoomed_in.zoom == view.zoom  # the fit already took the largest zoom that fits


def test_the_fit_centres_on_the_midpoint():
    view = fit([COURIER, HOME], W, H, PAD, MAX_ZOOM)
    (ax, ay), (bx, by) = view.to_area(*COURIER), view.to_area(*HOME)
    assert (ax + bx) / 2 == pytest.approx(W / 2) and (ay + by) / 2 == pytest.approx(H / 2)


def test_identical_points_use_the_max_zoom():
    assert fit([HOME, HOME], W, H, PAD, MAX_ZOOM).zoom == MAX_ZOOM


def test_a_single_point_centres_at_the_single_point_zoom():
    view = fit([COURIER], W, H, PAD, MAX_ZOOM)
    assert view.zoom == SINGLE_POINT_ZOOM
    assert view.to_area(*COURIER) == pytest.approx((W / 2, H / 2))


def test_far_apart_points_zoom_out():
    assert fit([(51.51, -0.13), (37.77, -122.42)], W, H, PAD, MAX_ZOOM).zoom < 6


def test_points_across_the_antimeridian_take_the_short_way_round():
    a, b = (-17.0, 179.95), (-17.0, -179.95)
    view = fit([a, b], W, H, PAD, MAX_ZOOM)
    assert view.zoom >= 10
    for point in (a, b):
        x, y = view.to_area(*point)
        assert PAD <= x <= W - PAD and PAD <= y <= H - PAD


def test_high_latitudes_clamp_instead_of_blowing_up():
    assert lonlat_to_px(89.99, 10.0, 4) == lonlat_to_px(MAX_LAT, 10.0, 4)
    assert lonlat_to_px(-90.0, 10.0, 4)[1] == pytest.approx(2 ** 4 * TILE)
    view = fit([(89.0, 0.0), (88.9, 0.1)], W, H, PAD, MAX_ZOOM)
    assert 0 <= view.zoom <= MAX_ZOOM


def test_the_tiles_cover_the_whole_map_and_wrap_x():
    view = fit([(-17.0, 179.95), (-17.0, -179.95)], W, H, PAD, MAX_ZOOM)
    tiles = tiles_for(view)
    n = 2 ** view.zoom
    assert all(0 <= t.x < n and 0 <= t.y < n for t in tiles)
    assert {t.x for t in tiles} >= {0, n - 1}  # both sides of the antimeridian
    for px in range(0, W, 97):
        for py in range(0, H, 97):
            assert any(t.dx <= px < t.dx + TILE and t.dy <= py < t.dy + TILE for t in tiles), (px, py)


def test_tiles_off_the_top_of_the_world_are_left_out():
    view = fit([(85.0, 0.0)], W, H, PAD, MAX_ZOOM)
    assert all(t.y >= 0 for t in tiles_for(view))
