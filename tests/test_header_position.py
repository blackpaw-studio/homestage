"""A bottom header is the same band mirrored to the bottom edge of the 1088 video square: ink only there, and
never in the panel rows below the video."""

from __future__ import annotations

import pytest
from PIL import Image, ImageChops

from director.card.header.clock import ClockPose
from director.card.header.paint import HeaderPose, paint_header
from director.card.header.tokens import FRAME, ISLAND_H, ISLAND_TOP, KEYLINE, RESERVE
from tests.header_pin import BACKDROP, TEMPLATES
from tests.test_header_island import TIMES, header

VIDEO = FRAME
BAND = RESERVE
LIFT = ISLAND_TOP - (RESERVE - ISLAND_TOP - ISLAND_H)  # the bottom band sits this far above the video's edge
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
    assert top >= VIDEO - BAND - LIFT and bottom <= VIDEO - LIFT


@pytest.mark.parametrize("height", CANVASES)
def test_a_top_header_is_the_default_and_inks_only_the_top_band(height) -> None:
    base = _base(height)
    assert paint_header(base, POSE, "top").tobytes() == paint_header(base, POSE).tobytes()
    top, bottom = _changed_rows(base, paint_header(base, POSE))
    assert top >= 0 and bottom <= BAND


def test_a_bottom_header_keeps_the_bands_internal_layout() -> None:
    base = _base(VIDEO)
    up = paint_header(base, POSE, "top").crop((0, 0, FRAME, BAND))
    down = paint_header(base, POSE, "bottom").crop((0, VIDEO - BAND - LIFT, FRAME, VIDEO - LIFT))
    assert up.tobytes() == down.tobytes()


AA_TOLERANCE_PX = 1  # the capsule's antialiased edge row may or may not clear the difference threshold
KEYLINE_TOLERANCE_PX = KEYLINE + AA_TOLERANCE_PX  # the keyline is drawn just outside ISLAND_TOP and the capsule's end


def _island_margins(position: str) -> tuple[int, int]:
    """Rows between the island's ink and the video square's top and bottom edge (clock off, so only the island)."""
    now = TIMES["9:14"]
    activity, ha = TEMPLATES["text"](now)
    pose = header(activity, ha=ha, clock=False).pose(now, None)
    base = Image.new("RGB", (FRAME, FRAME + 354), BACKDROP)
    top, bottom = _changed_rows(base, paint_header(base, pose, position))
    return top, VIDEO - bottom


def test_a_bottom_island_sits_as_far_from_the_bottom_edge_as_a_top_one_does_from_the_top() -> None:
    top_margin, _ = _island_margins("top")
    _, bottom_margin = _island_margins("bottom")
    assert abs(top_margin - ISLAND_TOP) <= KEYLINE_TOLERANCE_PX
    assert abs(bottom_margin - top_margin) <= AA_TOLERANCE_PX
