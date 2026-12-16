"""A header's position (per-source setting) and the templates it may draw (the Now Playing card's exclusion)
compose: both survive with_clock, with_position and LiveRenderer delegation, whatever the order."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest
from PIL import Image, ImageChops

from director.__main__ import NO_NOW_PLAYING_ISLAND
from director.activities.board import ActivityBoard
from director.card.header.renderer import LiveRenderer
from director.card.header.tokens import RESERVE
from director.card.service import headed, with_header
from director.rules import StreamSource
from tests.test_activity_feed import NP_ENTITY, TZ, BigInner, np_activity, np_player
from tests.test_card_feed import SOURCE, FakeHa

T0 = datetime(2026, 12, 7, 2, 14, 5, tzinfo=timezone.utc)
SETTLED = T0 + timedelta(seconds=10)  # the island's own transition is over


def board() -> ActivityBoard:
    ha = FakeHa()
    ha.data = {**ha.data, NP_ENTITY: np_player("playing")}
    return ActivityBoard(lambda: (np_activity(),), ha)


def inked_bands(renderer) -> tuple[bool, bool]:
    """Whether the header drew over the video's top band and its bottom band, once settled. The clock is off, so
    any ink is the island."""
    def frame(now: datetime) -> Image.Image:
        return renderer.render(SOURCE.card, FakeHa(), now, image=None, tile=lambda *_: None, map_tiles=None,
                               api_key=None).image.convert("RGB")
    frame(T0)
    painted = frame(SETTLED)
    plain = BigInner().render(SOURCE.card, FakeHa(), SETTLED, image=None, tile=lambda *_: None, map_tiles=None,
                              api_key=None).image.convert("RGB")
    diff = ImageChops.difference(painted, plain)
    w, h = diff.size
    return (diff.crop((0, 0, w, RESERVE)).getbbox() is not None,
            diff.crop((0, h - RESERVE, w, h)).getbbox() is not None)


STEPS = {"clock": lambda r: r.with_clock(False), "position": lambda r: r.with_position("bottom")}


def build(templates, live: bool):
    b = board()
    factory = lambda tz: with_header(BigInner(), tz, b, None, templates=templates)  # noqa: E731
    return LiveRenderer(factory, lambda: type("L", (), {"tz": TZ.key})()) if live else factory(TZ)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("order", list(permutations(STEPS)))
def test_the_island_is_in_the_bottom_band_whatever_order_clock_and_position_are_set(order, live):
    renderer = build(None, live)
    for step in order:
        renderer = STEPS[step](renderer)
    assert inked_bands(renderer) == (False, True)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("order", list(permutations(STEPS)))
def test_a_header_excluding_now_playing_stays_without_its_island_whatever_the_position(order, live):
    renderer = build(NO_NOW_PLAYING_ISLAND, live)
    for step in order:
        renderer = STEPS[step](renderer)
    assert inked_bands(renderer) == (False, False)


def test_a_camera_stream_set_to_the_bottom_shows_the_now_playing_island_there():
    source = StreamSource(id="cam", name="Cam", url="rtsp://cam/x", header_position="bottom", clock=False)
    assert inked_bands(headed(build(None, True), source)) == (False, True)
