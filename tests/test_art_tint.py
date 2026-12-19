"""The cover-art tint: a pure function of the thumbnail, None when the cover has no color worth borrowing."""

from __future__ import annotations

import colorsys

import pytest
from PIL import Image

from director.activities.art_tint import TINT_MIN_SATURATION, TINT_MIN_VALUE, art_tint

SIZE = 64


def solid(rgb: tuple[int, int, int], alpha: int = 255) -> Image.Image:
    return Image.new("RGBA", (SIZE, SIZE), (*rgb, alpha))


def with_patch(base: Image.Image, rgb: tuple[int, int, int], share: float) -> Image.Image:
    """`base` with the top `share` of its rows painted `rgb`."""
    out = base.copy()
    rows = int(SIZE * share)
    out.paste(Image.new("RGBA", (SIZE, rows), (*rgb, 255)), (0, 0))
    return out


def hsv(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(*(c / 255 for c in rgb))


def hue_gap(a: float, b: float) -> float:
    d = abs(a - b) % 1.0
    return min(d, 1.0 - d)


def test_a_vivid_single_hue_cover_gives_that_hue():
    tint = art_tint(solid((220, 30, 40)))
    assert tint is not None
    assert hue_gap(hsv(tint)[0], hsv((220, 30, 40))[0]) < 0.02


def test_a_dark_saturated_cover_is_lifted_to_read_on_black():
    tint = art_tint(solid((40, 8, 60)))
    assert tint is not None
    h, s, v = hsv(tint)
    assert v >= TINT_MIN_VALUE - 0.01 and s >= TINT_MIN_SATURATION - 0.01
    assert hue_gap(h, hsv((40, 8, 60))[0]) < 0.03


def test_a_pastel_cover_keeps_its_hue_and_is_pulled_to_the_saturation_floor():
    tint = art_tint(solid((200, 220, 255)))
    assert tint is not None
    assert hue_gap(hsv(tint)[0], hsv((200, 220, 255))[0]) < 0.03
    assert hsv(tint)[1] >= TINT_MIN_SATURATION - 0.01


def test_the_most_saturated_well_populated_hue_wins_not_a_small_vivid_speck():
    muted_blue = (90, 100, 150)
    speck = with_patch(solid(muted_blue), (255, 0, 0), 0.03)  # a vivid red sliver: under the minimum share
    tint = art_tint(speck)
    assert tint is not None and hue_gap(hsv(tint)[0], hsv(muted_blue)[0]) < 0.03


def test_a_well_populated_vivid_hue_beats_a_muted_one():
    cover = with_patch(solid((90, 100, 150)), (255, 0, 0), 0.5)
    tint = art_tint(cover)
    assert tint is not None and hue_gap(hsv(tint)[0], 0.0) < 0.03


@pytest.mark.parametrize("rgb", [(128, 128, 128), (0, 0, 0), (255, 255, 255), (30, 30, 34), (10, 2, 2)])
def test_gray_black_and_white_covers_give_none(rgb):
    assert art_tint(solid(rgb)) is None


def test_transparent_pixels_are_ignored():
    assert art_tint(solid((220, 30, 40), alpha=0)) is None
    corners = with_patch(solid((220, 30, 40), alpha=0), (30, 200, 60), 0.5)
    tint = art_tint(corners)
    assert tint is not None and hue_gap(hsv(tint)[0], hsv((30, 200, 60))[0]) < 0.03


def test_it_is_deterministic_and_does_not_touch_its_input():
    image = with_patch(solid((90, 100, 150)), (255, 0, 0), 0.5)
    before = image.tobytes()
    assert art_tint(image) == art_tint(image) and image.tobytes() == before
