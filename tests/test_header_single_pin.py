"""With one activity active the header is exactly what it was before pairs existed: every pinned frame matches."""

from __future__ import annotations

import pytest

from tests.header_pin import PAINT_COSTS, STATIC_TIMES, TEMPLATES, TRACE_SCENARIOS, load, static_digest, trace_pin


@pytest.mark.parametrize("clock", (True, False), ids=("clock", "noclock"))
@pytest.mark.parametrize("at", STATIC_TIMES)
@pytest.mark.parametrize("template", TEMPLATES)
def test_a_lone_island_paints_the_pinned_frame(template, at, clock) -> None:
    key = f"{template}-{at}-{'clock' if clock else 'noclock'}"
    assert static_digest(template, at, clock) == load()["static"][key]


@pytest.mark.parametrize("cost", PAINT_COSTS)
@pytest.mark.parametrize("scenario", TRACE_SCENARIOS, ids=lambda make: make.__name__)
async def test_a_lone_islands_motion_paints_the_pinned_frames(scenario, cost) -> None:
    assert await trace_pin(scenario, cost) == load()["trace"][f"{scenario.__name__}-{cost}"]
