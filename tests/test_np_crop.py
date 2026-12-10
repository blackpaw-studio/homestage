"""Where the Now Playing card places artwork so it covers its box with no empty band."""

from __future__ import annotations

import pytest

from director.card.np_crop import PORTRAIT_CROP_BIAS, cover_placement

CANVAS = 1088
CASES = {"portrait": (800, 1200), "square": (1000, 1000), "landscape": (1600, 900), "tall": (300, 2000)}
ASPECT_TOLERANCE = 0.01  # the scaled size is rounded to whole pixels


@pytest.mark.parametrize("name", CASES)
def test_the_scaled_image_covers_the_canvas_with_its_aspect_kept(name: str) -> None:
    sw, sh = CASES[name]
    c = cover_placement(sw, sh, CANVAS, CANVAS, PORTRAIT_CROP_BIAS)
    assert c.width >= CANVAS and c.height >= CANVAS
    assert 0 <= c.x <= c.width - CANVAS and 0 <= c.y <= c.height - CANVAS  # the window sits inside the image
    assert c.width / c.height == pytest.approx(sw / sh, rel=ASPECT_TOLERANCE)
    assert c.width == CANVAS or c.height == CANVAS  # scaled no more than it has to be


def test_portrait_art_is_cropped_evenly_top_and_bottom() -> None:
    c = cover_placement(800, 1200, CANVAS, CANVAS, PORTRAIT_CROP_BIAS)
    assert c.x == 0
    assert c.y > 0 and abs(c.y - (c.height - CANVAS - c.y)) <= 1


def test_landscape_art_is_cropped_evenly_left_and_right() -> None:
    c = cover_placement(1600, 900, CANVAS, CANVAS, PORTRAIT_CROP_BIAS)
    assert c.y == 0
    assert abs(c.x - (c.width - CANVAS - c.x)) <= 1


def test_square_art_is_not_cropped_on_a_square_canvas() -> None:
    assert cover_placement(1000, 1000, CANVAS, CANVAS, PORTRAIT_CROP_BIAS) == (CANVAS, CANVAS, 0, 0)


def test_the_default_is_a_centred_crop() -> None:
    c = cover_placement(800, 1200, CANVAS, CANVAS)
    assert abs(c.y - (c.height - CANVAS - c.y)) <= 1


def test_a_wide_box_is_covered_too() -> None:
    c = cover_placement(800, 1200, 1088, 660)
    assert c.width == 1088 and c.height >= 660
