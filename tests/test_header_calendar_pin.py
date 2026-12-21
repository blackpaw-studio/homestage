"""The calendar chip paints the signed-off frames (regenerate only with sign-off: scripts/header-pin.py --calendar)."""

from __future__ import annotations

import zlib

import pytest

from tests.header_pin import CALENDAR_KINDS, CALENDAR_STATES, calendar_frame, calendar_key, load_calendar


@pytest.mark.parametrize("state", CALENDAR_STATES)
@pytest.mark.parametrize("kind", CALENDAR_KINDS)
def test_the_calendar_chip_paints_the_pinned_frame(kind, state) -> None:
    assert zlib.crc32(calendar_frame(state, kind).tobytes()) == load_calendar()["static"][calendar_key(state, kind)]


def test_the_lone_chip_without_the_clock_paints_the_pinned_frame() -> None:
    key = calendar_key("countdown", "lone", clock=False)
    assert zlib.crc32(calendar_frame("countdown", "lone", clock=False).tobytes()) == load_calendar()["static"][key]
