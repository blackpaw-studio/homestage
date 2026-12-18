"""The Now Playing island paints the signed-off frame (regenerate only with sign-off: scripts/header-pin.py)."""

from __future__ import annotations

import json
import zlib

import pytest

from tests.header_pin import NP_PIN_PATH, NP_STATES, NP_TINT, NP_TINTED, np_frame

PINNED = json.loads(NP_PIN_PATH.read_text())["static"]


@pytest.mark.parametrize("state", NP_STATES)
def test_the_now_playing_island_paints_the_pinned_frame(state) -> None:
    assert zlib.crc32(np_frame(state).tobytes()) == PINNED[f"now_playing-{state}-9:14-clock"]


def test_the_tinted_now_playing_island_paints_the_pinned_frame() -> None:
    assert zlib.crc32(np_frame(tint=NP_TINT).tobytes()) == PINNED[f"now_playing-{NP_TINTED}-9:14-clock"]
