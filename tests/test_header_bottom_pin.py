"""The header at the bottom edge paints the pinned frame (regenerate only with sign-off: scripts/header-pin.py)."""

from __future__ import annotations

import json
import zlib

import pytest

from tests.header_pin import BOTTOM_PIN_PATH, STATIC_TIMES, bottom_frame

PINNED = json.loads(BOTTOM_PIN_PATH.read_text())["static"]


@pytest.mark.parametrize("at", STATIC_TIMES)
def test_a_bottom_header_paints_the_pinned_frame(at) -> None:
    assert zlib.crc32(bottom_frame("text", at).tobytes()) == PINNED[f"text-{at}-clock-bottom"]
