"""A bottom header is the same band mirrored to the bottom edge of the 1088 video square: ink only there, and
never in the panel rows below the video."""

from __future__ import annotations

import pytest
from PIL import Image, ImageChops

from director.card.header.clock import ClockPose
from director.card.header.paint import HeaderPose, paint_header
from director.card.header.tokens import FRAME, RESERVE

VIDEO = FRAME
BAND = RESERVE
POSE = HeaderPose(clock=ClockPose("12:34", FRAME / 2, "m"))
CANVASES = (FRAME, FRAME + 354)  # a bare video square, and the overlay canvas with its panel area below


def _base(height: int) -> Image.Image:
    return Image.new("RGBA", (FRAME, height), (40, 90, 140, 255))


def _changed_rows(a: Image.Image, b: Image.Image) -> tuple[int, int]:
    box = ImageChops.difference(a, b).getbbox(alpha_only=False)
    assert box is not None, "nothing was painted"
    return box[1], box[3]


@pytest.mark.parametrize("height", CANVASES)
def test_a_bottom_header_inks_only_the_bottom_band_of_the_video(height) -> None:
    base = _base(height)
    top, bottom = _changed_rows(base, paint_header(base, POSE, "bottom"))
    assert top >= VIDEO - BAND and bottom <= VIDEO


@pytest.mark.parametrize("height", CANVASES)
def test_a_top_header_is_the_default_and_inks_only_the_top_band(height) -> None:
    base = _base(height)
    assert paint_header(base, POSE, "top").tobytes() == paint_header(base, POSE).tobytes()
    top, bottom = _changed_rows(base, paint_header(base, POSE))
    assert top >= 0 and bottom <= BAND


def test_a_bottom_header_keeps_the_bands_internal_layout() -> None:
    base = _base(VIDEO)
    up = paint_header(base, POSE, "top").crop((0, 0, FRAME, BAND))
    down = paint_header(base, POSE, "bottom").crop((0, VIDEO - BAND, FRAME, VIDEO))
    assert up.tobytes() == down.tobytes()
